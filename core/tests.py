from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import Client, SimpleTestCase, TestCase, override_settings

from core.audit import log_activity
from core.models import ActivityLog, Category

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
        entries = ActivityLog.objects.filter(user__username="kasir").order_by("activity")
        self.assertEqual(list(entries.values_list("activity", flat=True)), ["login", "logout"])
        self.assertTrue(all(entry.object_type == "sesi" for entry in entries))

    def test_perubahan_pada_sandi_dan_pin_disamarkan_dalam_log(self):
        owner = User.objects.create_user(username="pemilik", password="KataSandi-pemilik-123!")

        entry = log_activity(
            user=owner,
            activity="pengaturan.diubah",
            object_type="pengaturan",
            object_id="1",
            changes={
                "nama_toko": {"lama": "Toko Lama", "baru": "Toko Baru"},
                "password": "sandi-rahasia",
                "pin_pemilik": "pin-rahasia",
                "detail": [{"current_password": "sandi-lama"}],
            },
        )

        self.assertEqual(entry.actor_username, "pemilik")
        self.assertEqual(entry.object_id, "1")
        self.assertEqual(entry.changes["password"], "[DIHAPUS]")
        self.assertEqual(entry.changes["pin_pemilik"], "[DIHAPUS]")
        self.assertEqual(entry.changes["detail"][0]["current_password"], "[DIHAPUS]")
        self.assertNotIn("sandi-rahasia", str(entry.changes))
        self.assertNotIn("pin-rahasia", str(entry.changes))


class ActivityLogAccessTests(TestCase):
    def test_hanya_pemilik_dapat_melihat_log(self):
        cashier = User.objects.create_user(
            username="kasir", password="KataSandi-kasir-123!", role=User.Role.CASHIER
        )
        self.client.force_login(cashier)

        response = self.client.get("/pemilik/log-aktivitas/")

        self.assertEqual(response.status_code, 403)

    def test_pemilik_dapat_melihat_log(self):
        owner = User.objects.create_user(username="pemilik", password="KataSandi-pemilik-123!")
        self.client.force_login(owner)
        log_activity(user=owner, activity="uji", object_type="sistem")

        response = self.client.get("/pemilik/log-aktivitas/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Log Aktivitas")
        self.assertContains(response, "pemilik")


class CategoryManagementTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-kategori", password="Pass-pemilik-123!")
        self.client.force_login(self.owner)

    def test_pemilik_dapat_menambah_melihat_dan_mengubah_kategori_dengan_log(self):
        response = self.client.post("/pemilik/kategori/tambah/", {"name": "Minuman"})
        self.assertRedirects(response, "/pemilik/kategori/")
        category = Category.objects.get(name="Minuman")
        self.assertEqual(category.is_archived, False)
        self.assertEqual(ActivityLog.objects.get().activity, "kategori.ditambahkan")

        response = self.client.get("/pemilik/kategori/")
        self.assertContains(response, "Minuman")

        response = self.client.post(f"/pemilik/kategori/{category.pk}/ubah/", {"name": "Minuman Dingin"})
        self.assertRedirects(response, "/pemilik/kategori/")
        category.refresh_from_db()
        self.assertEqual(category.name, "Minuman Dingin")
        self.assertEqual(ActivityLog.objects.order_by("activity").last().activity, "kategori.diubah")

    def test_nama_ganda_tidak_diterima_termasuk_perbedaan_huruf(self):
        Category.objects.create(name="Makanan")
        response = self.client.post("/pemilik/kategori/tambah/", {"name": "mAkAnAn"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nama kategori sudah digunakan.")
        self.assertEqual(Category.objects.count(), 1)

    def test_arsip_mengubah_status_tanpa_menghapus_dan_dicatat(self):
        category = Category.objects.create(name="Sembako")
        response = self.client.post(f"/pemilik/kategori/{category.pk}/arsip/")
        self.assertRedirects(response, "/pemilik/kategori/")
        category.refresh_from_db()
        self.assertTrue(category.is_archived)
        self.assertTrue(Category.objects.filter(pk=category.pk).exists())
        self.assertEqual(ActivityLog.objects.get().activity, "kategori.diarsipkan")

    def test_kasir_ditolak_dan_get_tidak_mengarsipkan(self):
        cashier = User.objects.create_user(
            username="kasir-kategori", password="Pass-kasir-123!", role=User.Role.CASHIER
        )
        category = Category.objects.create(name="Roti")
        self.client.force_login(cashier)
        self.assertEqual(self.client.get("/pemilik/kategori/").status_code, 403)
        self.assertEqual(self.client.post(f"/pemilik/kategori/{category.pk}/arsip/").status_code, 403)
        category.refresh_from_db()
        self.assertFalse(category.is_archived)


@override_settings(ROOT_URLCONF="core.tests_urls")
class RoleAccessTests(TestCase):
    def test_kasir_ditolak_membuka_url_khusus_pemilik(self):
        cashier = User.objects.create_user(
            username="kasir", password="KataSandi-kasir-123!", role=User.Role.CASHIER
        )
        self.client.force_login(cashier)

        response = self.client.get("/khusus-pemilik/")

        self.assertEqual(response.status_code, 403)

    def test_pemilik_dapat_membuka_url_khusus_pemilik(self):
        owner = User.objects.create_user(username="pemilik", password="KataSandi-pemilik-123!")
        self.client.force_login(owner)

        response = self.client.get("/khusus-pemilik/")

        self.assertEqual(response.status_code, 200)

    def test_kasir_dapat_membuka_area_kasir_dan_pemilik(self):
        cashier = User.objects.create_user(
            username="kasir", password="KataSandi-kasir-123!", role=User.Role.CASHIER
        )
        self.client.force_login(cashier)

        response = self.client.get("/kasir-dan-pemilik/")

        self.assertEqual(response.status_code, 200)

    def test_stok_masuk_menghormati_izin_kasir(self):
        cashier = User.objects.create_user(
            username="kasir", password="KataSandi-kasir-123!", role=User.Role.CASHIER,
            can_receive_stock=True,
        )
        self.client.force_login(cashier)

        response = self.client.get("/stok-masuk/")

        self.assertEqual(response.status_code, 200)
