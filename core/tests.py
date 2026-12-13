from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from decimal import Decimal
from django.db import IntegrityError, transaction
from unittest.mock import patch
from django.test import Client, SimpleTestCase, TestCase, override_settings

from core.audit import log_activity
from core.barcodes import code39_svg
from core.models import ActivityLog, Category, PriceHistory, Product, StockMovement
from core.services import InsufficientStockError, apply_stock_movement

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


class ProductManagementTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-produk", password="Pass-pemilik-123!")
        self.category = Category.objects.create(name="Minuman Produk")
        self.client.force_login(self.owner)

    def _product_payload(self, **overrides):
        data = {
            "sku": "MIN-001", "barcode": "8991234567890", "name": "Air Mineral",
            "category": self.category.pk, "unit": "botol", "purchase_price": "1500.00",
            "selling_price": "2500.00", "minimum_stock": "5",
        }
        data.update(overrides)
        return data

    def test_pemilik_dapat_menambah_melihat_mengubah_dan_mencatat_produk(self):
        response = self.client.post("/pemilik/produk/tambah/", self._product_payload())
        self.assertRedirects(response, "/pemilik/produk/")
        product = Product.objects.get(sku="MIN-001")
        self.assertEqual(product.stock, 0)
        self.assertEqual(str(product.average_cost), "0.00")
        self.assertEqual(ActivityLog.objects.get().activity, "produk.ditambahkan")

        response = self.client.get("/pemilik/produk/")
        self.assertContains(response, "Air Mineral")
        self.assertContains(response, "8991234567890")

        response = self.client.post(
            f"/pemilik/produk/{product.pk}/ubah/",
            self._product_payload(name="Air Mineral Dingin", purchase_price="1600.00", stock="99", average_cost="999"),
        )
        self.assertRedirects(response, "/pemilik/produk/")
        product.refresh_from_db()
        self.assertEqual(product.name, "Air Mineral Dingin")
        self.assertEqual(product.purchase_price, Decimal("1600.00"))
        self.assertEqual(product.stock, 0)
        self.assertEqual(product.average_cost, Decimal("0.00"))
        self.assertEqual(ActivityLog.objects.filter(object_type="produk").count(), 2)

    def test_sku_barcode_dan_harga_divalidasi(self):
        Product.objects.create(sku="MIN-001", barcode="123", name="Awal", category=self.category)
        response = self.client.post("/pemilik/produk/tambah/", self._product_payload(sku="min-001"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "SKU sudah digunakan.")

        response = self.client.post("/pemilik/produk/tambah/", self._product_payload(sku="MIN-002", barcode="123"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Barcode sudah digunakan.")

        response = self.client.post("/pemilik/produk/tambah/", self._product_payload(sku="MIN-003", barcode="", selling_price="-1"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].has_error("selling_price"))
        self.assertEqual(Product.objects.count(), 1)

    def test_barcode_boleh_kosong_dan_duplikasi_sku_ditangani_database(self):
        first = Product.objects.create(sku="S-1", barcode=None, name="A", category=self.category)
        second = Product.objects.create(sku="S-2", barcode=None, name="B", category=self.category)
        self.assertNotEqual(first.pk, second.pk)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product.objects.create(sku="S-1", name="Duplikat", category=self.category)

    def test_arsipkan_dan_aktifkan_kembali_tanpa_menghapus_dengan_log(self):
        product = Product.objects.create(sku="MIN-004", name="Teh", category=self.category)
        response = self.client.post(f"/pemilik/produk/{product.pk}/arsip/")
        self.assertRedirects(response, "/pemilik/produk/")
        product.refresh_from_db()
        self.assertTrue(product.is_archived)
        self.assertTrue(Product.objects.filter(pk=product.pk).exists())
        self.assertEqual(ActivityLog.objects.get().activity, "produk.diarsipkan")

        response = self.client.post(f"/pemilik/produk/{product.pk}/aktifkan/")
        self.assertRedirects(response, "/pemilik/produk/")
        product.refresh_from_db()
        self.assertFalse(product.is_archived)
        self.assertEqual(ActivityLog.objects.count(), 2)


class PriceHistoryTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-riwayat", password="Pass-pemilik-123!")
        self.category = Category.objects.create(name="Kategori Riwayat")
        self.client.force_login(self.owner)

    def _payload(self, **overrides):
        data = {
            "sku": "HIST-001", "barcode": "", "name": "Produk Riwayat",
            "category": self.category.pk, "unit": "pcs", "purchase_price": "1000.00",
            "selling_price": "1500.00", "minimum_stock": "0",
        }
        data.update(overrides)
        return data

    def test_produk_baru_mencatat_harga_awal_dan_edit_hanya_mencatat_harga_berubah(self):
        self.client.post("/pemilik/produk/tambah/", self._payload())
        product = Product.objects.get(sku="HIST-001")
        initial = list(PriceHistory.objects.filter(product=product).order_by("price_kind"))
        self.assertEqual(len(initial), 2)
        purchase = next(entry for entry in initial if entry.price_kind == PriceHistory.PriceKind.PURCHASE)
        selling = next(entry for entry in initial if entry.price_kind == PriceHistory.PriceKind.SELLING)
        self.assertIsNone(purchase.old_price)
        self.assertEqual(purchase.new_price, Decimal("1000.00"))
        self.assertIsNone(selling.old_price)
        self.assertEqual(selling.new_price, Decimal("1500.00"))
        self.assertEqual(purchase.user, self.owner)
        self.assertEqual(purchase.actor_username, self.owner.username)
        self.assertIsNotNone(purchase.changed_at)

        self.client.post(
            f"/pemilik/produk/{product.pk}/ubah/",
            self._payload(name="Nama berubah saja"),
        )
        self.assertEqual(PriceHistory.objects.filter(product=product).count(), 2)

        self.client.post(
            f"/pemilik/produk/{product.pk}/ubah/",
            self._payload(name="Nama berubah lagi", purchase_price="1100.00"),
        )
        self.assertEqual(PriceHistory.objects.filter(product=product).count(), 3)
        changed = PriceHistory.objects.get(product=product, price_kind=PriceHistory.PriceKind.PURCHASE,
                                           old_price=Decimal("1000.00"))
        self.assertEqual(changed.new_price, Decimal("1100.00"))
        self.assertEqual(changed.user, self.owner)

        self.client.post(
            f"/pemilik/produk/{product.pk}/ubah/",
            self._payload(name="Harga jual berubah", purchase_price="1100.00", selling_price="1600.00"),
        )
        self.assertEqual(PriceHistory.objects.filter(product=product).count(), 4)
        self.assertTrue(PriceHistory.objects.filter(
            product=product, price_kind=PriceHistory.PriceKind.SELLING,
            old_price=Decimal("1500.00"), new_price=Decimal("1600.00"),
        ).exists())

    def test_histori_produk_dan_perubahan_harga_disimpan_atomik(self):
        self.client.post("/pemilik/produk/tambah/", self._payload())
        product = Product.objects.get(sku="HIST-001")
        with patch("core.views.PriceHistory.objects.bulk_create", side_effect=RuntimeError("gagal menulis histori")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    f"/pemilik/produk/{product.pk}/ubah/",
                    self._payload(purchase_price="1200.00"),
                )
        product.refresh_from_db()
        self.assertEqual(product.purchase_price, Decimal("1000.00"))
        self.assertEqual(PriceHistory.objects.filter(product=product).count(), 2)

    def test_hanya_pemilik_dapat_melihat_histori_dan_tidak_ada_mutasi_via_halaman(self):
        self.client.post("/pemilik/produk/tambah/", self._payload())
        product = Product.objects.get(sku="HIST-001")
        url = f"/pemilik/produk/{product.pk}/riwayat-harga/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Harga beli")
        self.assertContains(response, self.owner.username)
        self.assertContains(response, "Harga jual")
        count = PriceHistory.objects.filter(product=product).count()
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertEqual(PriceHistory.objects.filter(product=product).count(), count)

        cashier = User.objects.create_user(
            username="kasir-riwayat", password="Pass-kasir-123!", role=User.Role.CASHIER
        )
        self.client.force_login(cashier)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url).status_code, 403)

    def test_kasir_ditolak_mengelola_produk(self):
        cashier = User.objects.create_user(
            username="kasir-produk", password="Pass-kasir-123!", role=User.Role.CASHIER
        )
        product = Product.objects.create(sku="MIN-005", name="Susu", category=self.category)
        self.client.force_login(cashier)
        self.assertEqual(self.client.get("/pemilik/produk/").status_code, 403)
        self.assertEqual(self.client.post(f"/pemilik/produk/{product.pk}/arsip/").status_code, 403)
        self.assertEqual(self.client.post(f"/pemilik/produk/{product.pk}/aktifkan/").status_code, 403)
        product.refresh_from_db()
        self.assertFalse(product.is_archived)


class ProductBarcodeTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-barcode", password="Pass-pemilik-123!")
        self.category = Category.objects.create(name="Kategori Barcode")
        self.client.force_login(self.owner)

    def make_product(self, sku, barcode=None):
        return Product.objects.create(
            sku=sku, barcode=barcode, name=f"Produk {sku}", category=self.category,
        )

    def test_form_mendukung_input_scanner_dan_enter_barcode_mencegah_submit(self):
        response = self.client.get("/pemilik/produk/tambah/")
        self.assertContains(response, "event.key === \"Enter\"")
        self.assertContains(response, "event.target.id === \"id_barcode\"")
        self.assertContains(response, "event.preventDefault()")

        response = self.client.post("/pemilik/produk/tambah/", {
            "sku": "SCAN-01", "barcode": "4006381333931", "name": "Produk Pindai",
            "category": self.category.pk, "unit": "pcs", "purchase_price": "10.00",
            "selling_price": "20.00", "minimum_stock": "0",
        })
        self.assertRedirects(response, "/pemilik/produk/")
        product = Product.objects.get(sku="SCAN-01")
        self.assertEqual(product.barcode, "4006381333931")
        self.assertEqual(product.barcode_source, Product.BarcodeSource.MANUFACTURER)

    def test_buat_barcode_internal_unik_dicatat_dan_label_dapat_dicetak(self):
        product = self.make_product("INT-01")
        url = f"/pemilik/produk/{product.pk}/barcode/"
        self.assertContains(self.client.get(url), "Buat barcode internal")

        response = self.client.post(url)
        self.assertRedirects(response, url)
        product.refresh_from_db()
        self.assertRegex(product.barcode, r"^INT[A-F0-9]{12}$")
        self.assertEqual(product.barcode_source, Product.BarcodeSource.INTERNAL)
        entry = ActivityLog.objects.get(activity="produk.barcode_internal.dibuat")
        self.assertEqual(entry.user, self.owner)
        self.assertEqual(entry.object_id, str(product.pk))
        self.assertEqual(entry.changes["barcode"]["baru"], product.barcode)
        self.assertEqual(entry.changes["jenis"], "internal")

        response = self.client.get(url)
        self.assertContains(response, "Barcode internal toko · bukan GS1")
        self.assertContains(response, "Cetak label")
        self.assertContains(response, "<svg")

    def test_barcode_yang_sudah_ada_tidak_ditindih(self):
        product = self.make_product("MFG-01", barcode="8901234567890")
        response = self.client.post(f"/pemilik/produk/{product.pk}/barcode/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Barcode yang ada tidak diubah.")
        product.refresh_from_db()
        self.assertEqual(product.barcode, "8901234567890")
        self.assertEqual(product.barcode_source, Product.BarcodeSource.MANUFACTURER)
        self.assertFalse(ActivityLog.objects.filter(activity="produk.barcode_internal.dibuat").exists())

    def test_generator_memastikan_barcode_unik_saat_terjadi_kolisi(self):
        first = self.make_product("UNIQ-1")
        second = self.make_product("UNIQ-2")
        with patch("core.views.secrets.token_hex", side_effect=["a" * 12, "a" * 12, "b" * 12]):
            self.client.post(f"/pemilik/produk/{first.pk}/barcode/")
            self.client.post(f"/pemilik/produk/{second.pk}/barcode/")
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertNotEqual(first.barcode, second.barcode)
        self.assertEqual(first.barcode, "INT" + "A" * 12)
        self.assertEqual(second.barcode, "INT" + "B" * 12)

    def test_hanya_pemilik_dapat_membuat_barcode_internal(self):
        cashier = User.objects.create_user(
            username="kasir-barcode", password="Pass-kasir-123!", role=User.Role.CASHIER
        )
        product = self.make_product("OWNER-ONLY")
        self.client.force_login(cashier)
        url = f"/pemilik/produk/{product.pk}/barcode/"
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url).status_code, 403)
        product.refresh_from_db()
        self.assertIsNone(product.barcode)

    def test_code39_svg_menghasilkan_barcode_untuk_kode_internal(self):
        svg = code39_svg("INT012345ABCDEF")
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("<rect", svg)
        self.assertEqual(code39_svg("kode?tidak-valid"), "")


class StockMovementServiceTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-stok", password="Pass-pemilik-123!")
        self.category = Category.objects.create(name="Kategori Stok")
        self.product = Product.objects.create(sku="STK-001", name="Produk Stok", category=self.category)

    def move(self, movement_type, quantity, **kwargs):
        return apply_stock_movement(
            product_id=self.product.pk,
            movement_type=movement_type,
            quantity=quantity,
            reason=kwargs.pop("reason", "Alasan pengujian"),
            user=kwargs.pop("user", self.owner),
            **kwargs,
        )

    def test_layanan_memperbarui_stok_dan_mencatat_semua_field_pergerakan(self):
        movement = self.move(
            StockMovement.MovementType.OPENING, 10, reason="Saldo awal", reference="OP-001"
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 10)
        self.assertEqual(movement.created_at is not None, True)
        self.assertEqual(movement.product, self.product)
        self.assertEqual(movement.movement_type, StockMovement.MovementType.OPENING)
        self.assertEqual(movement.quantity, 10)
        self.assertEqual(movement.stock_before, 0)
        self.assertEqual(movement.stock_after, 10)
        self.assertEqual(movement.reason, "Saldo awal")
        self.assertEqual(movement.reference, "OP-001")
        self.assertEqual(movement.user, self.owner)
        self.assertEqual(movement.actor_username, self.owner.username)

    def test_semua_jenis_pergerakan_menggunakan_delta_bertanda(self):
        cases = [
            (StockMovement.MovementType.OPENING, 10),
            (StockMovement.MovementType.INBOUND, 4),
            (StockMovement.MovementType.SALE, -3),
            (StockMovement.MovementType.VOID, 3),
            (StockMovement.MovementType.ADJUSTMENT, -2),
            (StockMovement.MovementType.OUTBOUND, -1),
        ]
        for movement_type, quantity in cases:
            self.move(movement_type, quantity)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 11)
        self.assertEqual(StockMovement.objects.count(), len(cases))
        for movement in StockMovement.objects.all():
            self.assertEqual(movement.stock_after, movement.stock_before + movement.quantity)

    def test_layanan_menolak_stok_negatif_tanpa_mengubah_data(self):
        with self.assertRaises(InsufficientStockError):
            self.move(StockMovement.MovementType.OUTBOUND, -1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 0)
        self.assertFalse(StockMovement.objects.exists())

    def test_layanan_menolak_delta_atau_metadata_yang_tidak_valid(self):
        invalid = [
            (StockMovement.MovementType.INBOUND, 0, "Alasan"),
            (StockMovement.MovementType.INBOUND, 1.5, "Alasan"),
            (StockMovement.MovementType.INBOUND, -1, "Alasan"),
            (StockMovement.MovementType.SALE, 1, "Alasan"),
            ("tidak_dikenal", 1, "Alasan"),
            (StockMovement.MovementType.INBOUND, 1, "   "),
        ]
        for movement_type, quantity, reason in invalid:
            with self.subTest(movement_type=movement_type, quantity=quantity, reason=reason):
                with self.assertRaises(ValidationError):
                    self.move(movement_type, quantity, reason=reason)
        self.assertFalse(StockMovement.objects.exists())

    def test_perubahan_produk_hanya_dapat_mengubah_stok_lewat_layanan(self):
        self.product.stock = 1
        with self.assertRaises(ValidationError):
            self.product.save()
        with self.assertRaises(ValidationError):
            Product.objects.filter(pk=self.product.pk).update(stock=1)
        with self.assertRaises(ValidationError):
            Product.objects.bulk_create([
                Product(sku="STK-002", name="Produk bypass", category=self.category, stock=1)
            ])
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 0)

    def test_produk_dan_pergerakan_stok_disimpan_atomik(self):
        with patch("core.services.StockMovement.objects.create", side_effect=RuntimeError("gagal mencatat")):
            with self.assertRaises(RuntimeError):
                self.move(StockMovement.MovementType.INBOUND, 5)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 0)
        self.assertFalse(StockMovement.objects.exists())

    def test_catatan_pergerakan_tidak_dapat_diubah_atau_dihapus(self):
        movement = self.move(StockMovement.MovementType.INBOUND, 5)
        movement.reason = "Diubah"
        with self.assertRaises(ValidationError):
            movement.save()
        with self.assertRaises(ValidationError):
            movement.delete()
        with self.assertRaises(ValidationError):
            StockMovement.objects.filter(pk=movement.pk).update(reason="Diubah")
        with self.assertRaises(ValidationError):
            StockMovement.objects.filter(pk=movement.pk).delete()
        self.assertTrue(StockMovement.objects.filter(pk=movement.pk, reason="Alasan pengujian").exists())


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
