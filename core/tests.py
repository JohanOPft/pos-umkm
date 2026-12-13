from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import Client, SimpleTestCase, TestCase

User = get_user_model()


class HalamanBerandaTests(TestCase):
    def test_beranda_menampilkan_layout_dasar(self):
        user = User.objects.create_user(username="pemilik", password="KataSandi-kuat-123!")
        self.client.force_login(user)
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sistem Kasir POS UMKM")
        self.assertContains(response, '<html lang="id">')

    def test_beranda_mengarahkan_pengguna_yang_belum_masuk(self):
        response = self.client.get("/")

        self.assertRedirects(response, "/masuk/?next=/")


class KonfigurasiDatabaseTests(SimpleTestCase):
    def test_database_dikonfigurasi_menggunakan_mariadb(self):
        from django.conf import settings

        self.assertEqual(settings.DATABASES["default"]["ENGINE"], "django.db.backends.mysql")


class UserModelTests(TestCase):
    def test_pin_pemilik_disimpan_sebagai_hash_dan_dapat_diverifikasi(self):
        owner = User(username="pemilik", role=User.Role.OWNER)
        owner.set_owner_pin("827361")
        owner.set_password("KataSandi-kuat-123!")
        owner.save()

        owner.refresh_from_db()
        self.assertNotEqual(owner.owner_pin_hash, "827361")
        self.assertTrue(owner.check_owner_pin("827361"))
        self.assertFalse(owner.check_owner_pin("000000"))

    def test_pin_tidak_dapat_ditetapkan_untuk_kasir(self):
        cashier = User(username="kasir", role=User.Role.CASHIER)

        with self.assertRaises(ValueError):
            cashier.set_owner_pin("827361")

    def test_hanya_satu_akun_kasir_dapat_dibuat(self):
        User.objects.create_user(username="kasir-1", password="Pass-kasir-123!", role=User.Role.CASHIER)

        with self.assertRaises(IntegrityError):
            User.objects.create_user(username="kasir-2", password="Pass-kasir-123!", role=User.Role.CASHIER)

    def test_izin_stok_masuk_hanya_untuk_pemilik_atau_kasir_yang_diizinkan(self):
        owner = User.objects.create_user(username="pemilik", password="Pass-pemilik-123!")
        cashier = User.objects.create_user(
            username="kasir", password="Pass-kasir-123!", role=User.Role.CASHIER,
            can_receive_stock=True,
        )

        self.assertTrue(owner.can_stock_in)
        self.assertTrue(cashier.can_stock_in)

    def test_login_dan_logout_dapat_dilakukan(self):
        User.objects.create_user(username="kasir", password="KataSandi-kasir-123!", role=User.Role.CASHIER)
        client = Client()

        response = client.post("/masuk/", {"username": "kasir", "password": "KataSandi-kasir-123!"})
        self.assertRedirects(response, "/")
        self.assertTrue(client.session.get("_auth_user_id"))

        response = client.post("/keluar/")
        self.assertRedirects(response, "/masuk/")
        self.assertNotIn("_auth_user_id", client.session)
