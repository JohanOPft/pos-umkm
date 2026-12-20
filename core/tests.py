from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django import forms
from decimal import Decimal
from datetime import datetime, timedelta, timezone as dt_timezone
import uuid
import re
from io import BytesIO
from openpyxl import load_workbook
from django.db import IntegrityError, transaction, connection, close_old_connections
from unittest.mock import patch
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from core.audit import log_activity
from core.barcodes import code39_svg
from core.models import ActivityLog, CashSession, Category, Discount, PriceHistory, Product, StockMovement, Sale, SaleItem, Payment, StoreProfile, Income, Expense
from core.services import (InsufficientStockError, apply_stock_movement,
                           calculate_cart_discounts, calculate_discount_amount,
                           calculate_expected_cash, open_cash_session, verify_special_discount_pin, create_sale,
                           void_sale, close_cash_session, record_cash_entry, calculate_session_cash,
                           allocate_proportional_discount)
from core.templatetags.rupiah import format_rupiah, format_rupiah_decimal, format_rupiah_input
from core.views import RupiahDecimalField, CheckoutPaymentForm, CashSessionOpenForm, CashSessionCloseForm, SpecialDiscountForm

User = get_user_model()


class RupiahFormattingTests(SimpleTestCase):
    def test_nominal_rupiah_dibulatkan_dan_diberi_pemisah_ribuan(self):
        self.assertEqual(format_rupiah(Decimal("100000.49")), "100.000")
        self.assertEqual(format_rupiah(Decimal("100000.50")), "100.001")

    def test_desimal_hpp_tetap_ditampilkan(self):
        self.assertEqual(format_rupiah_decimal(Decimal("100000.20")), "100.000,20")

    def test_nominal_awal_pembayaran_tidak_menampilkan_desimal_titik(self):
        self.assertEqual(format_rupiah_input(Decimal("3500.00")), "3500")
        self.assertEqual(format_rupiah_input(Decimal("3500.50")), "3.500,50")


class DiscountCalculationTests(SimpleTestCase):
    def test_nominal_rupiah_menerima_titik_ribuan_dan_koma_desimal(self):
        field = RupiahDecimalField(max_digits=14, decimal_places=2)
        self.assertEqual(field.clean("20.000"), Decimal("20000"))
        self.assertEqual(field.clean("20.000,50"), Decimal("20000.50"))
        self.assertEqual(field.clean("20000.00"), Decimal("20000.00"))

    def test_nominal_kosong_pembayaran_dianggap_nol_dan_invalid_ditolak(self):
        form = CheckoutPaymentForm({"cash_amount": "", "qris_amount": "3500", "idempotency_key": str(uuid.uuid4())})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["cash_amount"], Decimal("0"))
        self.assertEqual(form.cleaned_data["qris_amount"], Decimal("3500"))
        decimal_dot = CheckoutPaymentForm({"cash_amount": "3500.00", "qris_amount": "", "idempotency_key": str(uuid.uuid4())})
        self.assertTrue(decimal_dot.is_valid(), decimal_dot.errors)
        self.assertEqual(decimal_dot.cleaned_data["cash_amount"], Decimal("3500.00"))
        self.assertNotEqual(decimal_dot.cleaned_data["cash_amount"], Decimal("350000"))
        for invalid in ("abc", "Rp3.500", "-1"):
            form = CheckoutPaymentForm({"cash_amount": invalid, "qris_amount": "", "idempotency_key": str(uuid.uuid4())})
            self.assertFalse(form.is_valid())
            self.assertTrue(form.errors["cash_amount"])

    def test_form_nominal_lain_menggunakan_validasi_rupiah(self):
        opening = CashSessionOpenForm({"opening_balance": "20.000"})
        self.assertTrue(opening.is_valid(), opening.errors)
        self.assertEqual(opening.cleaned_data["opening_balance"], Decimal("20000"))
        self.assertFalse(CashSessionOpenForm({"opening_balance": "dua"}).is_valid())
        self.assertFalse(CashSessionCloseForm({"physical_cash": "Rp100"}).is_valid())
        self.assertFalse(SpecialDiscountForm({"amount": "-1", "owner_pin": "123456"}).is_valid())

    def test_semua_field_nominal_rupiah_menerima_format_dan_menolak_teks_atau_negatif_dalam_bahasa_indonesia(self):
        from core.views import (ProductForm, StockInForm, CashEntryForm, DiscountSettingForm)
        fields = [
            ProductForm.base_fields["purchase_price"], ProductForm.base_fields["selling_price"],
            StockInForm.base_fields["unit_purchase_price"],
            CashSessionOpenForm.base_fields["opening_balance"],
            CashSessionCloseForm.base_fields["physical_cash"],
            CheckoutPaymentForm.base_fields["cash_amount"], CheckoutPaymentForm.base_fields["qris_amount"],
            CashEntryForm.base_fields["amount"], DiscountSettingForm.base_fields["value"],
            SpecialDiscountForm.base_fields["amount"],
        ]
        for field in fields:
            with self.subTest(field=field.label):
                self.assertEqual(field.clean("20.000"), Decimal("20000"))
                self.assertEqual(field.clean("3500.00"), Decimal("3500.00"))
                with self.assertRaises(forms.ValidationError) as invalid:
                    field.clean("teks")
                self.assertTrue(any("Masukkan" in message for message in invalid.exception.messages))
                with self.assertRaises(forms.ValidationError) as negative:
                    field.clean("-1")
                self.assertTrue(any("Nominal" in message for message in negative.exception.messages))

    def test_potongan_persen_nominal_dan_batas_total_dibulatkan_setengah_ke_atas(self):
        self.assertEqual(calculate_discount_amount(Decimal("10000"), Discount.Kind.PERCENT, Decimal("12.5")), Decimal("1250"))
        self.assertEqual(calculate_discount_amount(Decimal("10000"), Discount.Kind.AMOUNT, Decimal("500.50")), Decimal("501"))
        self.assertEqual(calculate_discount_amount(Decimal("100"), Discount.Kind.AMOUNT, Decimal("500")), Decimal("100"))

    def test_nominal_produk_per_unit_lalu_diskon_transaksi_khusus(self):
        product = Product(selling_price=Decimal("1000.00"))
        product.pk = 17
        per_product = Discount(scope=Discount.Scope.PRODUCT, product=product, kind=Discount.Kind.AMOUNT, value=Decimal("100"))
        per_transaction = Discount(scope=Discount.Scope.TRANSACTION, kind=Discount.Kind.PERCENT, value=Decimal("10"))
        totals = calculate_cart_discounts(
            [{"product": product, "quantity": 3}], {product.pk: per_product}, per_transaction, Decimal("500")
        )
        self.assertEqual(totals["subtotal"], Decimal("3000.00"))
        self.assertEqual(totals["product_discount"], Decimal("300"))
        self.assertEqual(totals["transaction_discount"], Decimal("270"))
        self.assertEqual(totals["special_discount"], Decimal("500"))
        self.assertEqual(totals["total"], Decimal("1930.00"))

    def test_nominal_produk_tidak_melebihi_harga_jual_per_unit(self):
        product = Product(selling_price=Decimal("1000.00"))
        product.pk = 18
        rule = Discount(scope=Discount.Scope.PRODUCT, product=product, kind=Discount.Kind.AMOUNT, value=Decimal("1200"))
        totals = calculate_cart_discounts([{"product": product, "quantity": 2}], {product.pk: rule})
        self.assertEqual(totals["product_discount"], Decimal("2000"))
        self.assertEqual(totals["total"], Decimal("0.00"))

    def test_alokasi_diskon_largest_remainder_tepat_dua_desimal_dan_totalnya_akurat(self):
        from types import SimpleNamespace
        items = [SimpleNamespace(pk=1), SimpleNamespace(pk=2), SimpleNamespace(pk=3)]
        shares = allocate_proportional_discount(Decimal("1.00"), items,
            [Decimal("1"), Decimal("1"), Decimal("1")])
        self.assertEqual(shares, [Decimal("0.34"), Decimal("0.33"), Decimal("0.33")])
        self.assertEqual(sum(shares), Decimal("1.00"))


class DiscountSettingsTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-diskon", password="Pass-pemilik-123!")
        self.cashier = User.objects.create_user(username="kasir-diskon", password="Pass-kasir-123!", role=User.Role.CASHIER)
        category = Category.objects.create(name="Diskon")
        self.product = Product.objects.create(sku="DISC-1", name="Produk Diskon", category=category)

    def test_pemilik_dapat_mengatur_diskon_produk_dan_transaksi_dan_audit(self):
        self.client.force_login(self.owner)
        response = self.client.post("/pemilik/diskon/", {
            "scope": Discount.Scope.PRODUCT, "product": self.product.pk,
            "kind": Discount.Kind.PERCENT, "value": "15", "is_active": "on",
        })
        self.assertRedirects(response, "/pemilik/diskon/")
        product_discount = Discount.objects.get(target_slot=f"product:{self.product.pk}")
        self.assertEqual(product_discount.value, Decimal("15"))
        self.client.post("/pemilik/diskon/", {
            "scope": Discount.Scope.TRANSACTION, "product": "",
            "kind": Discount.Kind.AMOUNT, "value": "1000", "is_active": "on",
        })
        self.assertTrue(Discount.objects.filter(target_slot="transaction", is_active=True).exists())
        self.assertEqual(ActivityLog.objects.filter(activity="diskon.diatur").count(), 2)

    def test_kasir_tidak_dapat_mengatur_diskon(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get("/pemilik/diskon/").status_code, 403)


class SpecialDiscountPinTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-pin", password="Pass-pemilik-123!")
        self.owner.set_owner_pin("654321")
        self.owner.save(update_fields=("owner_pin_hash",))
        self.cashier = User.objects.create_user(username="kasir-pin", password="Pass-kasir-123!", role=User.Role.CASHIER)

    def test_lima_pin_salah_mengunci_akun_login_dan_penjualan_tetap_bisa_dilanjutkan(self):
        for attempt in range(1, 6):
            status, _ = verify_special_discount_pin(login_user_id=self.cashier.pk, pin="000000")
            self.assertEqual(status, "locked" if attempt == 5 else "invalid")
        locked_user = User.objects.get(pk=self.cashier.pk)
        self.assertEqual(locked_user.discount_pin_failed_attempts, 5)
        self.assertIsNotNone(locked_user.discount_pin_locked_until)

        open_cash_session(opening_balance=Decimal("10000"), user=self.cashier)
        category = Category.objects.create(name="Produk Tanpa PIN")
        product = Product.objects.create(sku="PIN-1", name="Produk", category=category, selling_price=Decimal("1000"))
        apply_stock_movement(product_id=product.pk, movement_type=StockMovement.MovementType.OPENING,
                             quantity=2, reason="Stok uji", user=self.cashier)
        self.client.force_login(self.cashier)
        response = self.client.post("/kasir/", {"action": "add", "product_id": product.pk, "quantity": 1})
        self.assertEqual(response.status_code, 302)
        status, _ = verify_special_discount_pin(login_user_id=self.cashier.pk, pin="654321")
        self.assertEqual(status, "locked")

    def test_pin_benar_menghapus_hitung_gagal_dan_kembali_mencatat_nilai_tanpa_pin(self):
        verify_special_discount_pin(login_user_id=self.cashier.pk, pin="000000")
        status, owner = verify_special_discount_pin(login_user_id=self.cashier.pk, pin="654321")
        self.assertEqual(status, "ok")
        self.assertEqual(owner, self.owner)
        self.cashier.refresh_from_db()
        self.assertEqual(self.cashier.discount_pin_failed_attempts, 0)
        self.assertIsNone(self.cashier.discount_pin_locked_until)

    def test_diskon_khusus_di_hal_kasir_diterapkan_setelah_diskon_otomatis_dan_audit_tanpa_pin(self):
        open_cash_session(opening_balance=Decimal("10000"), user=self.cashier)
        category = Category.objects.create(name="Diskon Khusus")
        product = Product.objects.create(sku="DISC-PIN-1", name="Teh Diskon", category=category,
                                         selling_price=Decimal("1000.00"))
        apply_stock_movement(product_id=product.pk, movement_type=StockMovement.MovementType.OPENING,
                             quantity=3, reason="Stok uji", user=self.cashier)
        Discount.objects.create(scope=Discount.Scope.PRODUCT, product=product, kind=Discount.Kind.PERCENT,
                                value=Decimal("10"), is_active=True)
        Discount.objects.create(scope=Discount.Scope.TRANSACTION, kind=Discount.Kind.PERCENT,
                                value=Decimal("5"), is_active=True)
        self.client.force_login(self.cashier)
        self.client.post("/kasir/", {"action": "add", "product_id": product.pk, "quantity": 2})
        response = self.client.post("/kasir/", {
            "action": "special_discount", "amount": "100", "owner_pin": "654321",
        })
        self.assertRedirects(response, "/kasir/")
        response = self.client.get("/kasir/")
        self.assertContains(response, "Diskon produk")
        self.assertContains(response, "Diskon transaksi otomatis")
        self.assertContains(response, "Diskon khusus")
        self.assertContains(response, "Rp1.610")
        entry = ActivityLog.objects.get(activity="kasir.diskon_khusus.diterapkan")
        self.assertEqual(entry.user, self.owner)
        self.assertNotIn("654321", str(entry.changes))


class CashSessionTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-kasir", password="Pass-pemilik-123!")
        self.cashier = User.objects.create_user(username="kasir-sesi", password="Pass-kasir-123!", role=User.Role.CASHIER)

    def test_buka_tutup_menghitung_selisih_mencatat_audit_dan_sesi_terkunci(self):
        self.client.force_login(self.cashier)
        response = self.client.post("/kasir/sesi/", {"opening_balance": "100000.00"})
        self.assertRedirects(response, "/kasir/sesi/")
        session = CashSession.objects.get()
        self.assertEqual(session.opening_balance, Decimal("100000.00"))
        self.assertEqual(ActivityLog.objects.get(activity="kasir.dibuka").user, self.cashier)

        response = self.client.post("/kasir/sesi/", {"physical_cash": "125000.00"})
        self.assertRedirects(response, "/kasir/sesi/")
        session.refresh_from_db()
        self.assertEqual(session.expected_balance, Decimal("100000.00"))
        self.assertEqual(session.difference, Decimal("25000.00"))
        self.assertFalse(session.is_open)
        self.assertEqual(ActivityLog.objects.filter(activity="kasir.ditutup").count(), 1)
        self.assertContains(self.client.get("/kasir/sesi/"), "Rp25.000")

    def test_satu_sesi_terbuka_dibatasi_di_database(self):
        from django.db import IntegrityError, transaction
        open_cash_session(opening_balance=Decimal("0"), user=self.owner)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CashSession.objects.create(opening_balance=Decimal("1"), opened_by=self.cashier)

    def test_pemilik_dapat_membuka_dan_akses_role_lain_ditolak(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get("/kasir/sesi/").status_code, 200)
        outsider = User.objects.create_user(username="staff", password="Pass-staff-123!", role="other")
        self.client.force_login(outsider)
        self.assertEqual(self.client.get("/kasir/sesi/").status_code, 403)

    def test_perhitungan_saldo_menerima_tunai_bersih_tanpa_qris(self):
        self.assertEqual(calculate_expected_cash(Decimal("50000"), Decimal("12500")), Decimal("62500"))


class PointOfSaleCartTests(TestCase):
    def setUp(self):
        self.cashier = User.objects.create_user(username="kasir-cart", password="Pass-kasir-123!", role=User.Role.CASHIER)
        self.category = Category.objects.create(name="Minuman Kasir")
        self.product = Product.objects.create(sku="MINUM-1", barcode="8990001", name="Teh Botol", category=self.category,
                                              selling_price=Decimal("12500.00"))
        apply_stock_movement(product_id=self.product.pk, movement_type=StockMovement.MovementType.OPENING,
                             quantity=3, reason="Stok uji", user=self.cashier)

    def open_register(self):
        open_cash_session(opening_balance=Decimal("50000"), user=self.cashier)
        self.client.force_login(self.cashier)

    def test_kasir_mewajibkan_sesi_terbuka(self):
        self.client.force_login(self.cashier)
        response = self.client.get("/kasir/")
        self.assertRedirects(response, "/kasir/sesi/")

    def test_cari_nama_sku_dan_barcode_menampilkan_info_server(self):
        self.open_register()
        for query in ("Teh Botol", "MINUM-1", "8990001"):
            response = self.client.get("/kasir/", {"q": query})
            self.assertContains(response, "Teh Botol")
            self.assertContains(response, "Rp12.500")
            self.assertContains(response, "Minuman Kasir")

    def test_enter_scan_barcode_menambahkan_satu_barang_dengan_harga_server(self):
        self.open_register()
        response = self.client.post("/kasir/", {"action": "search", "q": "8990001", "price": "1"})
        self.assertRedirects(response, "/kasir/")
        response = self.client.get("/kasir/")
        self.assertContains(response, "Teh Botol")
        self.assertContains(response, "Rp12.500")
        self.assertEqual(self.client.session["keranjang_kasir"][str(self.product.pk)], 1)

    def test_tambah_ubah_hapus_dan_stok_divalidasi_di_backend(self):
        self.open_register()
        response = self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 2, "price": "1"})
        self.assertRedirects(response, "/kasir/")
        self.assertEqual(self.client.session["keranjang_kasir"][str(self.product.pk)], 2)
        response = self.client.post("/kasir/", {"action": "update", "product_id": self.product.pk, "quantity": 4})
        self.assertEqual(self.client.session["keranjang_kasir"][str(self.product.pk)], 2)
        self.assertContains(response, "Stok Teh Botol tidak mencukupi")
        response = self.client.post("/kasir/", {"action": "update", "product_id": self.product.pk, "quantity": 3})
        self.assertRedirects(response, "/kasir/")
        response = self.client.get("/kasir/")
        self.assertContains(response, "Rp37.500")
        self.client.post("/kasir/", {"action": "remove", "product_id": self.product.pk})
        self.assertEqual(self.client.session["keranjang_kasir"], {})

    def test_produk_arsip_tidak_dapat_dicari_atau_ditambahkan(self):
        self.open_register()
        Product.objects.filter(pk=self.product.pk).update(is_archived=True)
        response = self.client.get("/kasir/", {"q": "8990001"})
        self.assertNotContains(response, "Teh Botol")
        response = self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 1})
        self.assertContains(response, "tidak ditemukan atau sudah diarsipkan")
        self.assertNotIn("keranjang_kasir", self.client.session)

    def test_barcode_tidak_ditemukan_memberi_pesan(self):
        self.open_register()
        response = self.client.post("/kasir/", {"action": "search", "q": "0000000"})
        self.assertContains(response, "Produk tidak ditemukan")

    def test_pembayaran_gabungan_snapshot_stok_kembalian_dan_idempotensi(self):
        self.open_register()
        self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 2})
        token = str(uuid.uuid4())
        payload = {"action": "checkout", "idempotency_key": token, "cash_amount": "20000", "qris_amount": "5000", "qris_confirmed": "yes"}
        receipt_response = self.client.post("/kasir/", payload)
        self.assertRedirects(receipt_response, f"/kasir/transaksi/{Sale.objects.get().pk}/struk/")
        self.assertRedirects(self.client.post("/kasir/", payload), f"/kasir/transaksi/{Sale.objects.get().pk}/struk/")
        self.assertEqual(Sale.objects.count(), 1)
        sale = Sale.objects.get()
        self.assertEqual(sale.total, Decimal("25000.00"))
        self.assertEqual(sale.change, Decimal("0.00"))
        self.assertEqual(sale.items.get().selling_price_snapshot, Decimal("12500.00"))
        self.assertEqual(sale.items.get().average_cost_snapshot, Decimal("0.00"))
        self.assertEqual(sale.payments.count(), 2)
        self.assertEqual(sale.items.count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 1)

    def test_struk_menggunakan_snapshot_harga_diskon_pembayaran_dan_lebar_cetak(self):
        self.open_register()
        self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 1})
        response = self.client.post("/kasir/", {"action": "checkout", "idempotency_key": str(uuid.uuid4()),
            "cash_amount": "15000", "qris_amount": "0"})
        sale = Sale.objects.get()
        self.assertRedirects(response, f"/kasir/transaksi/{sale.pk}/struk/")
        Product.objects.filter(pk=self.product.pk).update(selling_price=Decimal("99000.00"))

        response = self.client.get(f"/kasir/transaksi/{sale.pk}/struk/?width=80")
        self.assertContains(response, "Lebar 80 mm")
        self.assertContains(response, "Teh Botol")
        self.assertContains(response, "Rp12.500")
        self.assertNotContains(response, "Rp99.000")
        self.assertContains(response, "Tunai")
        self.assertContains(response, "Rp15.000")
        self.assertContains(response, "Rp2.500")
        self.assertContains(response, "window.print()")
        self.assertContains(response, "getBoundingClientRect().height * 25.4 / 96")
        self.assertContains(response, "size: ${width}mm ${heightMm}mm; margin: 0")

        self.client.get(f"/kasir/transaksi/{sale.pk}/struk/?width=invalid")
        sale.refresh_from_db()
        self.assertEqual(sale.total, Decimal("12500.00"))
        self.assertEqual(sale.change, Decimal("2500.00"))
        self.assertEqual(sale.payments.count(), 1)

    def test_identitas_toko_dapat_diubah_pemilik_dan_muncul_pada_struk(self):
        self.open_register()
        self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 1})
        self.client.post("/kasir/", {"action": "checkout", "idempotency_key": str(uuid.uuid4()),
            "cash_amount": "12500", "qris_amount": "0"})
        sale = Sale.objects.get()
        self.assertEqual(self.client.get("/pemilik/pengaturan-toko/").status_code, 403)
        self.client.force_login(User.objects.create_user(username="owner-receipt", password="Pass-owner-123!"))
        response = self.client.post("/pemilik/pengaturan-toko/", {
            "name": "Toko Melati", "address": "Jl. Mawar No. 5", "phone": "081234567890"})
        self.assertRedirects(response, "/pemilik/pengaturan-toko/")
        self.assertContains(self.client.get(f"/kasir/transaksi/{sale.pk}/struk/?width=58"), "Toko Melati")
        receipt = self.client.get(f"/kasir/transaksi/{sale.pk}/struk/?width=58")
        self.assertContains(receipt, "Jl. Mawar No. 5")
        self.assertContains(receipt, "081234567890")
        self.assertContains(receipt, "size: ${width}mm ${heightMm}mm; margin: 0")
        self.assertEqual(StoreProfile.objects.get(pk=1).name, "Toko Melati")

    def test_kolom_tunai_kosong_dan_qris_3500_dapat_dibayar(self):
        self.open_register()
        self.product.refresh_from_db()
        self.product.selling_price = Decimal("3500.00")
        self.product.save()
        self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 1})
        response = self.client.post("/kasir/", {"action": "checkout", "idempotency_key": str(uuid.uuid4()),
            "cash_amount": "", "qris_amount": "3500", "qris_confirmed": "yes"})
        self.assertRedirects(response, f"/kasir/transaksi/{Sale.objects.get().pk}/struk/")
        self.assertEqual(Sale.objects.get().payments.get().method, Payment.Method.QRIS)

    def test_tunai_awal_harga_3500_tampil_tanpa_desimal_dan_format_3500_dot_00_aman(self):
        self.open_register()
        self.product.refresh_from_db()
        self.product.selling_price = Decimal("3500.00")
        self.product.save()
        self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 1})
        response = self.client.get("/kasir/")
        self.assertContains(response, 'name="cash_amount"')
        self.assertContains(response, 'value="3500"')
        self.assertNotContains(response, 'value="3500.00"')
        response = self.client.post("/kasir/", {"action": "checkout", "idempotency_key": str(uuid.uuid4()),
            "cash_amount": "3500.00", "qris_amount": "0"})
        self.assertRedirects(response, f"/kasir/transaksi/{Sale.objects.get().pk}/struk/")
        self.assertEqual(Sale.objects.get().total, Decimal("3500.00"))
        self.assertEqual(Sale.objects.get().payments.get().amount, Decimal("3500.00"))

    def test_input_checkout_tidak_valid_menampilkan_pesan_indonesia(self):
        self.open_register()
        self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 1})
        response = self.client.post("/kasir/", {"action": "checkout", "idempotency_key": str(uuid.uuid4()),
            "cash_amount": "huruf", "qris_amount": "", "qris_confirmed": "yes"})
        self.assertContains(response, "Masukkan nominal yang valid")
        self.assertEqual(Sale.objects.count(), 0)

    def test_pembayaran_kurang_ditolak_tanpa_mengurangi_stok(self):
        self.open_register()
        self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 1})
        response = self.client.post("/kasir/", {"action": "checkout", "idempotency_key": str(uuid.uuid4()),
            "cash_amount": "12499", "qris_amount": "0"})
        self.assertContains(response, "Pembayaran kurang dari total transaksi")
        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 3)

    def test_stok_yang_berubah_sebelum_checkout_membuat_transaksi_ditolak(self):
        self.open_register()
        self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 2})
        apply_stock_movement(product_id=self.product.pk, movement_type=StockMovement.MovementType.OUTBOUND,
            quantity=-2, reason="Stok terpakai di transaksi bersamaan", user=self.cashier)
        response = self.client.post("/kasir/", {"action": "checkout", "idempotency_key": str(uuid.uuid4()),
            "cash_amount": "25000", "qris_amount": "0"})
        self.assertContains(response, "Stok Teh Botol tidak mencukupi")
        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(SaleItem.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(StockMovement.objects.filter(movement_type=StockMovement.MovementType.SALE).count(), 0)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 1)

    def test_qris_tanpa_konfirmasi_dan_stok_gagal_membatalkan_semua(self):
        self.open_register()
        self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 1})
        token = uuid.uuid4()
        response = self.client.post("/kasir/", {"action": "checkout", "idempotency_key": str(token), "cash_amount": "0", "qris_amount": "12500"})
        self.assertContains(response, "Konfirmasi penerimaan QRIS")
        self.assertEqual(Sale.objects.count(), 0)
        def gagal_setelah_stok_diubah(**kwargs):
            apply_stock_movement(**kwargs)
            raise RuntimeError("gagal setelah stok dan pergerakannya tersimpan")

        with patch("core.services.apply_stock_movement", side_effect=gagal_setelah_stok_diubah):
            with self.assertRaises(RuntimeError):
                create_sale(cart={str(self.product.pk): 1}, cash_session_id=CashSession.objects.get().pk,
                    cashier=self.cashier, cash_amount=Decimal("12500"), qris_amount=Decimal("0"),
                    idempotency_key=uuid.uuid4())
        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(SaleItem.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(StockMovement.objects.filter(movement_type=StockMovement.MovementType.SALE).count(), 0)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 3)

    def test_tunai_bersih_masuk_ke_saldo_tutup_kasir(self):
        self.open_register()
        self.client.post("/kasir/", {"action": "add", "product_id": self.product.pk, "quantity": 1})
        self.client.post("/kasir/", {"action": "checkout", "idempotency_key": str(uuid.uuid4()),
            "cash_amount": "15000", "qris_amount": "0"})
        response = self.client.post("/kasir/sesi/", {"physical_cash": "62500"})
        self.assertRedirects(response, "/kasir/sesi/")
        session = CashSession.objects.get()
        self.assertEqual(session.expected_balance, Decimal("62500.00"))
        self.assertEqual(session.difference, Decimal("0.00"))


class SaleHistoryAndVoidTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-void", password="Pass-owner-123!")
        self.owner.set_owner_pin("654321")
        self.owner.save(update_fields=("owner_pin_hash",))
        self.cashier = User.objects.create_user(username="kasir-void", password="Pass-cashier-123!", role=User.Role.CASHIER)
        self.session = open_cash_session(opening_balance=Decimal("50000"), user=self.cashier)
        category = Category.objects.create(name="Uji void")
        self.product = Product.objects.create(sku="VOID-1", name="Produk Void", category=category,
            selling_price=Decimal("10000.00"), average_cost=Decimal("4000.00"))
        apply_stock_movement(product_id=self.product.pk, movement_type=StockMovement.MovementType.OPENING,
            quantity=5, reason="Stok uji", user=self.cashier)
        self.sale = self.make_sale()
        self.client.force_login(self.cashier)

    def make_sale(self, *, cashier=None, idempotency_key=None):
        sale, _ = create_sale(cart={str(self.product.pk): 1}, cash_session_id=self.session.pk,
            cashier=cashier or self.cashier, cash_amount=Decimal("10000"), qris_amount=Decimal("0"),
            idempotency_key=idempotency_key or uuid.uuid4())
        return sale

    def test_riwayat_filter_nomor_tanggal_kasir_detail_dan_cetak_ulang(self):
        owner_sale = self.make_sale(cashier=self.owner)
        response = self.client.get("/kasir/riwayat/", {"number": self.sale.number})
        self.assertContains(response, self.sale.number)
        self.assertNotContains(response, owner_sale.number)
        response = self.client.get("/kasir/riwayat/", {"date_from": self.sale.created_at.date().isoformat(),
            "date_to": self.sale.created_at.date().isoformat()})
        self.assertContains(response, owner_sale.number)
        response = self.client.get("/kasir/riwayat/", {"cashier": self.owner.pk})
        self.assertContains(response, owner_sale.number)
        self.assertNotContains(response, self.sale.number)
        response = self.client.get(f"/kasir/riwayat/{self.sale.pk}/")
        self.assertContains(response, "Produk Void")
        self.assertContains(response, "Cetak ulang struk")
        self.assertContains(response, f"/kasir/transaksi/{self.sale.pk}/struk/?width=58")

    def test_alasan_void_wajib_dan_void_tidak_menghapus_transaksi(self):
        response = self.client.post(f"/kasir/riwayat/{self.sale.pk}/", {
            "reason": "", "pin": "654321", "refund_method": Sale.RefundMethod.CASH,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual(StockMovement.objects.filter(movement_type=StockMovement.MovementType.VOID).count(), 0)
        self.assertEqual(Sale.objects.get().status, Sale.Status.COMPLETED)


class CashLedgerTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-keuangan", password="Pass-owner-123!")
        self.owner.set_owner_pin("654321")
        self.owner.save(update_fields=("owner_pin_hash",))
        self.cashier = User.objects.create_user(username="kasir-keuangan", password="Pass-cashier-123!", role=User.Role.CASHIER)
        self.category = Category.objects.create(name="Keuangan")
        self.product = Product.objects.create(sku="CASH-1", name="Produk Kas", category=self.category,
            selling_price=Decimal("10000.00"), average_cost=Decimal("4000.00"))
        apply_stock_movement(product_id=self.product.pk, movement_type=StockMovement.MovementType.OPENING,
            quantity=10, reason="Stok kas", user=self.cashier)

    def sale(self, session, *, amount=Decimal("10000.00")):
        self.product.refresh_from_db()
        self.product.selling_price = amount
        self.product.save()
        sale, _ = create_sale(cart={str(self.product.pk): 1}, cash_session_id=session.pk, cashier=self.cashier,
            cash_amount=amount, qris_amount=Decimal("0"), idempotency_key=uuid.uuid4())
        return sale

    def entry(self, entry_type, session_method, amount, *, user=None):
        return record_cash_entry(entry_type=entry_type, entry_date=timezone.localdate(), category="Operasional",
            amount=Decimal(amount), description="Catatan uji", payment_method=session_method, user=user or self.owner)

    def test_pemilik_dapat_mencatat_dan_melihat_pemasukan_pengeluaran_dengan_audit(self):
        session = open_cash_session(opening_balance=Decimal("100000"), user=self.cashier)
        self.client.force_login(self.owner)
        income_response = self.client.post("/pemilik/keuangan/pemasukan/", {
            "date": timezone.localdate().isoformat(), "category": "Sewa rak", "amount": "2500",
            "description": "Pendapatan lain", "payment_method": Income.PaymentMethod.CASH,
        })
        self.assertRedirects(income_response, "/pemilik/keuangan/pemasukan/")
        expense_response = self.client.post("/pemilik/keuangan/pengeluaran/", {
            "date": timezone.localdate().isoformat(), "category": "Listrik", "amount": "500",
            "description": "Token listrik", "payment_method": Expense.PaymentMethod.CASH,
        })
        self.assertRedirects(expense_response, "/pemilik/keuangan/pengeluaran/")
        self.assertContains(self.client.get("/pemilik/keuangan/pengeluaran/"), "Token listrik")
        self.assertEqual(Income.objects.get().cash_session, session)
        self.assertEqual(Expense.objects.get().cash_session, session)
        self.assertEqual(ActivityLog.objects.filter(activity="keuangan.pemasukan.dicatat").count(), 1)
        self.assertEqual(ActivityLog.objects.filter(activity="keuangan.pengeluaran.dicatat").count(), 1)
        report = self.client.get("/pemilik/keuangan/laporan-kas/")
        self.assertContains(report, "Saldo akhir seharusnya")
        self.assertContains(report, "Rp102.000")

    def test_non_tunai_tidak_memerlukan_sesi_dan_tidak_mengubah_saldo(self):
        self.entry("income", Income.PaymentMethod.NON_CASH, "7000")
        self.entry("expense", Expense.PaymentMethod.NON_CASH, "2000")
        self.assertIsNone(Income.objects.get().cash_session)
        self.assertIsNone(Expense.objects.get().cash_session)
        self.assertEqual(CashSession.objects.count(), 0)

    def test_catatan_tunai_ditolak_jika_sesi_tidak_terbuka_dan_kasir_tidak_diizinkan(self):
        with self.assertRaisesMessage(ValidationError, "sesi kasir terbuka"):
            self.entry("income", Income.PaymentMethod.CASH, "1000")
        session = open_cash_session(opening_balance=Decimal("10000"), user=self.cashier)
        close_cash_session(session_id=session.pk, physical_cash=Decimal("10000"), user=self.cashier)
        with self.assertRaisesMessage(ValidationError, "sesi kasir terbuka"):
            self.entry("expense", Expense.PaymentMethod.CASH, "1000")
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.post("/pemilik/keuangan/pemasukan/", {}).status_code, 403)
        self.assertEqual(Income.objects.count(), 0)
        self.assertEqual(Expense.objects.count(), 0)

    def test_penjualan_dihitung_dari_transaksi_bukan_dicatat_ulang_dan_void_refund_masuk_rumus_sesi(self):
        session = open_cash_session(opening_balance=Decimal("100000"), user=self.cashier)
        regular_sale = self.sale(session, amount=Decimal("10000.00"))
        void_sale_record = self.sale(session, amount=Decimal("3000.00"))
        self.assertEqual(Income.objects.count(), 0)
        status, _ = void_sale(sale_id=void_sale_record.pk, user=self.cashier, pin="654321",
            reason="Salah input", refund_method=Sale.RefundMethod.CASH)
        self.assertEqual(status, "ok")
        self.entry("income", Income.PaymentMethod.CASH, "2500")
        self.entry("income", Income.PaymentMethod.NON_CASH, "9000")
        self.entry("expense", Expense.PaymentMethod.CASH, "500")
        self.entry("expense", Expense.PaymentMethod.NON_CASH, "2000")

        summary = calculate_session_cash(session)
        self.assertEqual(summary["sales_cash"], Decimal("13000.00"))
        self.assertEqual(summary["refunds"], Decimal("3000.00"))
        self.assertEqual(summary["incomes"], Decimal("2500.00"))
        self.assertEqual(summary["expenses"], Decimal("500.00"))
        self.assertEqual(summary["expected_balance"], Decimal("112000.00"))
        closed = close_cash_session(session_id=session.pk, physical_cash=Decimal("112000"), user=self.cashier)
        self.assertEqual(closed.expected_balance, Decimal("112000.00"))
        self.assertEqual(closed.difference, Decimal("0.00"))
        self.assertNotEqual(regular_sale.pk, void_sale_record.pk)

    def test_laporan_periode_menyajikan_saldo_per_sesi_dan_tidak_menjumlahkan_saldo_awal_akhir(self):
        first = open_cash_session(opening_balance=Decimal("100000"), user=self.cashier)
        self.entry("income", Income.PaymentMethod.CASH, "1000")
        close_cash_session(session_id=first.pk, physical_cash=Decimal("101000"), user=self.cashier)
        second = open_cash_session(opening_balance=Decimal("101000"), user=self.cashier)
        self.entry("expense", Expense.PaymentMethod.CASH, "2000")
        self.client.force_login(self.owner)
        response = self.client.get("/pemilik/keuangan/laporan-kas/", {
            "date_from": first.opened_at.date().isoformat(), "date_to": second.opened_at.date().isoformat(),
        })
        self.assertEqual(len(response.context["rows"]), 2)
        self.assertEqual(response.context["totals"]["cash_in"], Decimal("1000.00"))
        self.assertEqual(response.context["totals"]["cash_out"], Decimal("2000.00"))
        self.assertEqual(response.context["totals"]["net_flow"], Decimal("-1000.00"))
        self.assertEqual(response.context["rows"][0]["session"].opening_balance, Decimal("100000.00"))
        self.assertEqual(response.context["rows"][1]["session"].opening_balance, Decimal("101000.00"))

class SaleVoidAtomicTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-void-atomic", password="Pass-owner-123!")
        self.owner.set_owner_pin("654321")
        self.owner.save(update_fields=("owner_pin_hash",))
        self.cashier = User.objects.create_user(username="kasir-void-atomic", password="Pass-cashier-123!", role=User.Role.CASHIER)
        self.session = open_cash_session(opening_balance=Decimal("50000"), user=self.cashier)
        category = Category.objects.create(name="Uji void atomic")
        self.product = Product.objects.create(sku="VOID-ATOMIC-1", name="Produk Void Atomic", category=category,
            selling_price=Decimal("10000.00"), average_cost=Decimal("4000.00"))
        apply_stock_movement(product_id=self.product.pk, movement_type=StockMovement.MovementType.OPENING,
            quantity=5, reason="Stok uji", user=self.cashier)
        self.sale = create_sale(cart={str(self.product.pk): 1}, cash_session_id=self.session.pk,
            cashier=self.cashier, cash_amount=Decimal("10000"), qris_amount=Decimal("0"),
            idempotency_key=uuid.uuid4())[0]
        self.client.force_login(self.cashier)

    def test_pin_salah_dibatasi_dengan_counter_yang_sama_dan_tidak_void(self):
        for index in range(4):
            status, _ = void_sale(sale_id=self.sale.pk, user=self.cashier, pin="000000", reason="Salah PIN",
                                  refund_method=Sale.RefundMethod.CASH)
            self.assertEqual(status, "invalid")
        status, _ = void_sale(sale_id=self.sale.pk, user=self.cashier, pin="000000", reason="Salah PIN",
                              refund_method=Sale.RefundMethod.CASH)
        self.assertEqual(status, "locked")
        status, _ = void_sale(sale_id=self.sale.pk, user=self.cashier, pin="654321", reason="Coba lagi",
                              refund_method=Sale.RefundMethod.CASH)
        self.assertEqual(status, "locked")
        self.cashier.refresh_from_db()
        self.assertEqual(self.cashier.discount_pin_failed_attempts, 5)
        self.assertEqual(Sale.objects.get(pk=self.sale.pk).status, Sale.Status.COMPLETED)

    def test_void_mengembalikan_stok_dan_hpp_snapshot_mencatat_alasan_waktu_user_dan_metode(self):
        apply_stock_movement(product_id=self.product.pk, movement_type=StockMovement.MovementType.INBOUND,
            quantity=2, reason="Stok masuk setelah penjualan", user=self.cashier)
        self.product.refresh_from_db()
        self.product.average_cost = Decimal("5000.00")
        self.product.save(update_fields=("average_cost",))

        response = self.client.post(f"/kasir/riwayat/{self.sale.pk}/", {
            "reason": "Salah input", "pin": "654321", "refund_method": Sale.RefundMethod.QRIS,
        })
        self.assertRedirects(response, f"/kasir/riwayat/{self.sale.pk}/")
        self.sale.refresh_from_db()
        self.product.refresh_from_db()
        movement = StockMovement.objects.get(movement_type=StockMovement.MovementType.VOID)
        self.assertEqual(self.sale.status, Sale.Status.VOID)
        self.assertEqual(self.sale.void_reason, "Salah input")
        self.assertIsNotNone(self.sale.voided_at)
        self.assertEqual(self.sale.voided_by, self.cashier)
        self.assertEqual(self.sale.void_approved_by, self.owner)
        self.assertEqual(self.sale.refund_method, Sale.RefundMethod.QRIS)
        self.assertEqual(self.product.stock, 7)
        self.assertEqual(self.product.average_cost, Decimal("4857.14"))
        self.assertEqual(movement.quantity, 1)
        self.assertEqual(movement.reason, "Salah input")
        self.assertEqual(movement.reference, f"void:{self.sale.number}")
        self.assertEqual(Sale.objects.count(), 1)
        self.assertTrue(ActivityLog.objects.filter(activity="kasir.transaksi.void", object_id=str(self.sale.pk)).exists())

    def test_void_gagal_di_tengah_proses_merollback_status_stok_movement_dan_hpp(self):
        self.product.refresh_from_db()
        before_movements = StockMovement.objects.count()
        with patch("core.services.apply_stock_movement", side_effect=RuntimeError("simulasi gagal")):
            with self.assertRaises(RuntimeError):
                void_sale(sale_id=self.sale.pk, user=self.cashier, pin="654321", reason="Uji rollback",
                          refund_method=Sale.RefundMethod.CASH)
        self.sale.refresh_from_db()
        self.product.refresh_from_db()
        self.cashier.refresh_from_db()
        self.assertEqual(self.sale.status, Sale.Status.COMPLETED)
        self.assertEqual(self.product.stock, 4)
        self.assertEqual(self.product.average_cost, Decimal("4000.00"))
        self.assertEqual(StockMovement.objects.count(), before_movements)
        self.assertEqual(self.cashier.discount_pin_failed_attempts, 0)

    def test_void_hanya_sebelum_sesi_ditutup_tidak_bisa_dua_kali_dan_dikeluarkan_dari_saldo_kas(self):
        status, _ = void_sale(sale_id=self.sale.pk, user=self.cashier, pin="654321", reason="Refund tunai",
                              refund_method=Sale.RefundMethod.CASH)
        self.assertEqual(status, "ok")
        before_movements = StockMovement.objects.count()
        with self.assertRaises(ValidationError):
            void_sale(sale_id=self.sale.pk, user=self.cashier, pin="654321", reason="Void ulang",
                      refund_method=Sale.RefundMethod.CASH)
        closed = close_cash_session(session_id=self.session.pk, physical_cash=Decimal("50000"), user=self.cashier)
        self.assertEqual(closed.expected_balance, Decimal("50000.00"))
        self.assertEqual(StockMovement.objects.count(), before_movements)

    def test_sesi_tutup_mencegah_void_dan_pin_tidak_dikonsumsi(self):
        close_cash_session(session_id=self.session.pk, physical_cash=Decimal("60000"), user=self.cashier)
        with self.assertRaisesMessage(ValidationError, "selama sesi kasirnya masih terbuka"):
            void_sale(sale_id=self.sale.pk, user=self.cashier, pin="000000", reason="Terlambat",
                      refund_method=Sale.RefundMethod.CASH)
        self.cashier.refresh_from_db()
        self.assertEqual(self.cashier.discount_pin_failed_attempts, 0)
        self.assertEqual(Sale.objects.get().status, Sale.Status.COMPLETED)


class SalesReportTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-laporan-jual", password="Pass-owner-123!")
        self.owner.set_owner_pin("654321")
        self.owner.save(update_fields=("owner_pin_hash",))
        self.cashier = User.objects.create_user(username="kasir-laporan-jual", password="Pass-cashier-123!", role=User.Role.CASHIER)
        self.session = open_cash_session(opening_balance=Decimal("100000"), user=self.cashier)
        category = Category.objects.create(name="Laporan jual")
        self.product = Product.objects.create(sku="REPORT-SALE-1", name="Teh Snapshot", category=category,
            selling_price=Decimal("10000.00"), average_cost=Decimal("4000.00"))
        apply_stock_movement(product_id=self.product.pk, movement_type=StockMovement.MovementType.OPENING,
            quantity=10, reason="Stok laporan", user=self.cashier)
        Discount.objects.create(scope=Discount.Scope.PRODUCT, product=self.product, kind=Discount.Kind.PERCENT,
            value=Decimal("10"), is_active=True)
        self.client.force_login(self.owner)

    def make_sale(self, amount):
        self.product.refresh_from_db()
        self.product.selling_price = Decimal(amount)
        self.product.save()
        sale, _ = create_sale(cart={str(self.product.pk): 1}, cash_session_id=self.session.pk,
            cashier=self.cashier, cash_amount=Decimal(amount), qris_amount=Decimal("0"), idempotency_key=uuid.uuid4())
        return sale

    def report(self, start, end):
        return self.client.get("/pemilik/laporan/penjualan/", {
            "period": "custom", "date_from": start, "date_to": end,
        })

    def test_hanya_pemilik_dapat_membuka_laporan(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get("/pemilik/laporan/penjualan/").status_code, 403)

    def test_filter_harian_mingguan_bulanan_dan_rentang_tanggal(self):
        sale = self.make_sale("10000.00")
        today = timezone.localtime(sale.created_at).date()
        for period in ("daily", "weekly", "monthly"):
            response = self.client.get("/pemilik/laporan/penjualan/", {"period": period})
            self.assertEqual(response.status_code, 200)
            self.assertEqual([row["sale"].pk for row in response.context["rows"]], [sale.pk])
        response = self.report(today.isoformat(), today.isoformat())
        self.assertEqual([row["sale"].pk for row in response.context["rows"]], [sale.pk])
        response = self.client.get("/pemilik/laporan/penjualan/", {"period": "custom"})
        self.assertContains(response, "Tanggal awal wajib diisi")

    def test_laporan_memakai_snapshot_menampilkan_void_tapi_mengecualikannya_dari_netto(self):
        completed = self.make_sale("10000.00")
        voided = self.make_sale("20000.00")
        status, _ = void_sale(sale_id=voided.pk, user=self.cashier, pin="654321",
            reason="Void laporan", refund_method=Sale.RefundMethod.CASH)
        self.assertEqual(status, "ok")
        self.product.refresh_from_db()
        self.product.selling_price = Decimal("99000.00")
        self.product.save()

        report_date = timezone.localtime(completed.created_at).date().isoformat()
        response = self.report(report_date, report_date)
        self.assertEqual(response.context["net_sales"], Decimal("9000.00"))
        self.assertEqual(response.context["total_discounts"], Decimal("1000.00"))
        self.assertEqual(response.context["completed_count"], 1)
        self.assertEqual(response.context["void_count"], 1)
        self.assertEqual({row["sale"].pk for row in response.context["rows"]}, {completed.pk, voided.pk})
        self.assertContains(response, completed.number)
        self.assertContains(response, voided.number)
        self.assertContains(response, "Tunai")
        self.assertContains(response, "Dibatalkan")
        self.assertContains(response, "Rp9.000")
        self.assertNotContains(response, "Rp99.000")

    def test_filter_rentang_memakai_batas_hari_waktu_asia_jakarta(self):
        before_midnight = self.make_sale("10000.00")
        after_midnight = self.make_sale("10000.00")
        Sale.objects.filter(pk=before_midnight.pk).update(
            created_at=datetime(2026, 5, 10, 16, 59, tzinfo=dt_timezone.utc))
        Sale.objects.filter(pk=after_midnight.pk).update(
            created_at=datetime(2026, 5, 10, 17, 0, tzinfo=dt_timezone.utc))
        response = self.report("2026-05-10", "2026-05-10")
        self.assertEqual({row["sale"].pk for row in response.context["rows"]}, {before_midnight.pk})


class ProfitReportTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-laba", password="Pass-owner-123!")
        self.owner.set_owner_pin("654321")
        self.owner.save(update_fields=("owner_pin_hash",))
        self.cashier = User.objects.create_user(username="kasir-laba", password="Pass-cashier-123!", role=User.Role.CASHIER)
        self.session = open_cash_session(opening_balance=Decimal("100000"), user=self.cashier)
        category = Category.objects.create(name="Uji laba")
        self.tea = Product.objects.create(sku="PROFIT-TEA", name="Teh Snapshot", category=category,
            selling_price=Decimal("100.00"), average_cost=Decimal("20.00"))
        self.coffee = Product.objects.create(sku="PROFIT-COFFEE", name="Kopi Snapshot", category=category,
            selling_price=Decimal("200.00"), average_cost=Decimal("70.00"))
        for product in (self.tea, self.coffee):
            apply_stock_movement(product_id=product.pk, movement_type=StockMovement.MovementType.OPENING,
                quantity=10, reason="Stok uji laba", user=self.cashier)
        Discount.objects.create(scope=Discount.Scope.TRANSACTION, kind=Discount.Kind.PERCENT,
            value=Decimal("10"), is_active=True)
        self.client.force_login(self.owner)

    def create_sale(self, cart, payment, *, special=Decimal("0")):
        sale, _ = create_sale(cart={str(key): quantity for key, quantity in cart.items()},
            cash_session_id=self.session.pk, cashier=self.cashier, cash_amount=Decimal(payment),
            qris_amount=Decimal("0"), idempotency_key=uuid.uuid4(), special_amount=special)
        return sale

    def test_laporan_keuntungan_dan_produk_terlaris_memakai_snapshot_diskon_expense_dan_void(self):
        discounted_sale = self.create_sale({self.tea.pk: 1, self.coffee.pk: 1}, "265.00", special=Decimal("5"))
        Discount.objects.filter(scope=Discount.Scope.TRANSACTION).update(is_active=False)
        regular_sale = self.create_sale({self.tea.pk: 1}, "100.00")
        void_sale_record = self.create_sale({self.coffee.pk: 1}, "200.00")
        status, _ = void_sale(sale_id=void_sale_record.pk, user=self.cashier, pin="654321",
            reason="Transaksi uji batal", refund_method=Sale.RefundMethod.CASH)
        self.assertEqual(status, "ok")
        today = timezone.localdate()
        for entry_type, amount, method in (
            ("expense", "25.00", Expense.PaymentMethod.CASH),
            ("expense", "10.00", Expense.PaymentMethod.NON_CASH),
            ("income", "500.00", Income.PaymentMethod.CASH),
        ):
            record_cash_entry(entry_type=entry_type, entry_date=today, category="Operasional",
                amount=Decimal(amount), description="Uji laporan laba", payment_method=method, user=self.owner)

        for product in (self.tea, self.coffee):
            product.refresh_from_db()
            product.selling_price = Decimal("9999.00")
            product.average_cost = Decimal("9999.00")
            product.save(update_fields=("selling_price", "average_cost"))

        response = self.client.get("/pemilik/laporan/keuntungan/", {
            "period": "custom", "date_from": today.isoformat(), "date_to": today.isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["net_sales"], Decimal("365.00"))
        self.assertEqual(response.context["hpp_total"], Decimal("110.00"))
        self.assertEqual(response.context["gross_profit"], Decimal("255.00"))
        self.assertEqual(response.context["operating_expenses"], Decimal("35.00"))
        self.assertEqual(response.context["net_profit"], Decimal("220.00"))
        products = {product["name"]: product for product in response.context["best_sellers"]}
        self.assertEqual(products["Teh Snapshot"]["quantity"], 2)
        self.assertEqual(products["Teh Snapshot"]["revenue"], Decimal("188.33"))
        self.assertEqual(products["Teh Snapshot"]["hpp"], Decimal("40.00"))
        self.assertEqual(products["Teh Snapshot"]["gross_profit"], Decimal("148.33"))
        self.assertEqual(products["Kopi Snapshot"]["quantity"], 1)
        self.assertEqual(products["Kopi Snapshot"]["revenue"], Decimal("176.67"))
        self.assertEqual(products["Kopi Snapshot"]["gross_profit"], Decimal("106.67"))
        self.assertEqual(sum(p["gross_profit"] for p in products.values()), response.context["gross_profit"])
        self.assertEqual(sum(p["revenue"] for p in products.values()), response.context["net_sales"])
        self.assertNotContains(response, "Rp9.999,00")
        self.assertContains(response, "Teh Snapshot")
        self.assertContains(response, "Kopi Snapshot")

    def test_laporan_laba_hanya_bisa_dibuka_pemilik(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get("/pemilik/laporan/keuntungan/").status_code, 403)


class DashboardTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-dashboard", password="Pass-owner-123!")
        self.cashier = User.objects.create_user(username="kasir-dashboard", password="Pass-cashier-123!", role=User.Role.CASHIER)
        self.session = open_cash_session(opening_balance=Decimal("100000"), user=self.cashier)
        category = Category.objects.create(name="Dashboard")
        self.product = Product.objects.create(sku="DASH-1", name="Produk Snapshot", category=category,
            selling_price=Decimal("100.00"), average_cost=Decimal("20.00"), minimum_stock=1)
        apply_stock_movement(product_id=self.product.pk, movement_type=StockMovement.MovementType.OPENING,
            quantity=5, reason="Stok dashboard", user=self.cashier)
        self.low_product = Product.objects.create(sku="DASH-LOW", name="Produk Stok Menipis", category=category,
            minimum_stock=1)
        self.client.force_login(self.owner)

    def test_dashboard_menggunakan_metrik_laporan_snapshot_dan_mengecualikan_void(self):
        completed, _ = create_sale(cart={str(self.product.pk): 2}, cash_session_id=self.session.pk,
            cashier=self.cashier, cash_amount=Decimal("200"), qris_amount=Decimal("0"), idempotency_key=uuid.uuid4())
        voided, _ = create_sale(cart={str(self.product.pk): 1}, cash_session_id=self.session.pk,
            cashier=self.cashier, cash_amount=Decimal("100"), qris_amount=Decimal("0"), idempotency_key=uuid.uuid4())
        Sale.objects.filter(pk=voided.pk).update(status=Sale.Status.VOID)
        Expense.objects.create(date=timezone.localdate(), category="Operasional", amount=Decimal("15.00"),
            description="Biaya uji", payment_method=Expense.PaymentMethod.NON_CASH, user=self.owner,
            actor_username=self.owner.username)
        self.product.refresh_from_db()
        self.product.selling_price = Decimal("9999.00")
        self.product.average_cost = Decimal("9999.00")
        self.product.save(update_fields=("selling_price", "average_cost"))

        dashboard = self.client.get("/")
        profit = self.client.get("/pemilik/laporan/keuntungan/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.context["net_sales"], profit.context["net_sales"])
        self.assertEqual(dashboard.context["gross_profit"], profit.context["gross_profit"])
        self.assertEqual(dashboard.context["operating_expenses"], profit.context["operating_expenses"])
        self.assertEqual(dashboard.context["transaction_count"], 1)
        self.assertEqual(dashboard.context["products_sold"], 2)
        self.assertEqual(dashboard.context["best_seller"]["name"], "Produk Snapshot")
        self.assertIn(self.low_product, dashboard.context["low_stock_products"])
        self.assertEqual(dashboard.context["chart_data"][timezone.localtime(completed.created_at).hour], 1)
        self.assertEqual(sum(dashboard.context["chart_data"]), 1)
        self.assertContains(dashboard, "chart.js")
        self.assertContains(dashboard, "Produk Snapshot")
        self.assertNotContains(dashboard, "Rp9.999")

    def test_dashboard_hanya_pemilik_dan_menu_dikelompokkan(self):
        response = self.client.get("/")
        for heading in ("Kasir", "Produk &amp; Stok", "Keuangan", "Laporan", "Pengaturan"):
            self.assertContains(response, heading)
        self.client.force_login(self.cashier)
        denied = self.client.get("/")
        self.assertEqual(denied.status_code, 403)
        self.assertContains(self.client.get("/kasir/"), "Kasir")
        self.assertNotContains(self.client.get("/kasir/"), "Laporan keuntungan")


class ReportExportTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-ekspor", password="Pass-owner-123!")
        self.cashier = User.objects.create_user(username="kasir-ekspor", password="Pass-cashier-123!", role=User.Role.CASHIER)
        self.session = open_cash_session(opening_balance=Decimal("100000"), user=self.cashier)
        self.category = Category.objects.create(name="Ekspor")
        self.category.name = "@SUM(1,2)"
        self.category.save()
        self.product = Product.objects.create(sku="+EXPORT-1", name="=2+2", category=self.category,
            selling_price=Decimal("250.00"), average_cost=Decimal("90.00"), minimum_stock=3)
        apply_stock_movement(product_id=self.product.pk, movement_type=StockMovement.MovementType.OPENING,
            quantity=5, reason="-2+3", user=self.cashier)
        self.sale, _ = create_sale(cart={str(self.product.pk): 1}, cash_session_id=self.session.pk,
            cashier=self.cashier, cash_amount=Decimal("250.00"), qris_amount=Decimal("0"), idempotency_key=uuid.uuid4())
        self.today = timezone.localtime(self.sale.created_at).date()
        StoreProfile.objects.create(pk=1, name="Toko Uji Ekspor", address="Jalan Contoh 1", phone="08123456789")
        self.client.force_login(self.owner)

    def test_semua_laporan_dapat_diunduh_pdf_dan_xlsx_dengan_identitas_dan_filter(self):
        params = {"period": "custom", "date_from": self.today.isoformat(), "date_to": self.today.isoformat()}
        for report_type in ("sales", "profit", "best_sellers", "stock", "cash"):
            for file_format in ("pdf", "xlsx"):
                with self.subTest(report_type=report_type, file_format=file_format):
                    response = self.client.get(f"/pemilik/laporan/{report_type}/ekspor/{file_format}/", params)
                    self.assertEqual(response.status_code, 200)
                    if file_format == "pdf":
                        self.assertEqual(response["Content-Type"], "application/pdf")
                        self.assertTrue(response.content.startswith(b"%PDF-"))
                        self.assertIn(b"Toko Uji Ekspor", response.content)
                        self.assertIn(b"Jalan Contoh 1", response.content)
                        self.assertIn(b"08123456789", response.content)
                        self.assertIn(b"Periode:", response.content)
                        self.assertIn(f"{self.today:%d/%m/%Y}".encode(), response.content)
                        self.assertIn(b"Rp", response.content)
                        self.assertRegex(response.content, rb"\d{2}/\d{2}/\d{4} \d{2}:\d{2}")
                        self.assertIn(f"{self.today:%Y%m%d}".encode(), response["Content-Disposition"].encode())
                    else:
                        self.assertEqual(response["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                        workbook = load_workbook(BytesIO(response.content), data_only=False)
                        self.assertEqual(workbook["Ringkasan"]["A1"].value, "Toko Uji Ekspor")
                        self.assertEqual(workbook["Ringkasan"]["A2"].value, "Jalan Contoh 1")
                        self.assertEqual(workbook["Ringkasan"]["A3"].value, "08123456789")
                        self.assertEqual(workbook["Ringkasan"]["A4"].value, {
                            "sales": "Laporan Penjualan", "profit": "Laporan Keuntungan",
                            "best_sellers": "Laporan Produk Terlaris", "stock": "Laporan Stok",
                            "cash": "Laporan Kas",
                        }[report_type])
                        self.assertEqual(workbook["Ringkasan"]["B6"].data_type, "d")
                        self.assertEqual(workbook["Ringkasan"]["B6"].number_format, "dd/mm/yyyy hh:mm")
                        self.assertEqual(workbook["Ringkasan"]["B9"].data_type, "n")
                        self.assertEqual(workbook["Ringkasan"]["B9"].number_format, '"Rp" #,##0')
                        if report_type == "sales":
                            sheet = workbook["Rincian penjualan"]
                            self.assertEqual(sheet["B5"].data_type, "d")
                            self.assertEqual(sheet["B5"].number_format, "dd/mm/yyyy hh:mm")
                            self.assertEqual(sheet["D5"].number_format, '"Rp" #,##0')
                        elif report_type == "cash":
                            sheet = workbook["Kas per sesi"]
                            self.assertEqual(sheet["A5"].number_format, "dd/mm/yyyy hh:mm")
                            self.assertEqual(sheet["D5"].number_format, '"Rp" #,##0')
                        elif report_type == "stock":
                            sheet = workbook["Riwayat masuk-keluar"]
                            self.assertEqual(sheet["A5"].data_type, "d")
                            self.assertEqual(sheet["A5"].number_format, "dd/mm/yyyy")

    def test_excel_menyimpan_angka_sebagai_numerik_dan_teks_awalan_rumus_sebagai_teks(self):
        params = {"period": "custom", "date_from": self.today.isoformat(), "date_to": self.today.isoformat()}
        response = self.client.get("/pemilik/laporan/best_sellers/ekspor/xlsx/", params)
        workbook = load_workbook(BytesIO(response.content), data_only=False)
        overview = workbook["Ringkasan"]
        self.assertEqual(overview["B9"].data_type, "n")
        self.assertEqual(overview["B9"].value, 250)
        products = workbook["Produk terlaris"]
        self.assertEqual(products["A5"].value, "=2+2")
        self.assertEqual(products["A5"].data_type, "s")
        self.assertNotEqual(products["A5"].data_type, "f")

        stock_response = self.client.get("/pemilik/laporan/stock/ekspor/xlsx/", {
            "period": "custom", "date_from": self.today.isoformat(), "date_to": self.today.isoformat(),
        })
        stock_workbook = load_workbook(BytesIO(stock_response.content), data_only=False)
        inventory = stock_workbook["Persediaan per produk"]
        for cell, unsafe_text in (("A5", "=2+2"), ("B5", "+EXPORT-1"), ("C5", "@SUM(1,2)")):
            self.assertEqual(inventory[cell].value, unsafe_text)
            self.assertEqual(inventory[cell].data_type, "s")
        self.assertEqual(inventory["E5"].data_type, "n")
        movements = stock_workbook["Riwayat masuk-keluar"]
        reason_cell = next(cell for (cell,) in movements.iter_rows(min_row=5, min_col=7, max_col=7)
                           if cell.value == "-2+3")
        self.assertEqual(reason_cell.data_type, "s")

    def test_pdf_memformat_waktu_dan_nominal_rupiah(self):
        from core.report_exports import _pdf_value

        self.assertEqual(_pdf_value(datetime(2026, 12, 14, 15, 17)), "14/12/2026 15:17")
        self.assertEqual(_pdf_value(Decimal("35000.00")), "Rp35.000")

    def test_ekspor_mengikuti_filter_dan_hanya_pemilik(self):
        params = {"period": "custom", "date_from": self.today.isoformat(), "date_to": self.today.isoformat()}
        page = self.client.get("/pemilik/laporan/penjualan/", params)
        self.assertContains(page, "sales/ekspor/pdf/")
        self.assertContains(page, f"date_from={self.today.isoformat()}")
        self.client.force_login(self.cashier)
        for report_type in ("sales", "profit", "best_sellers", "stock", "cash"):
            self.assertEqual(self.client.get(f"/pemilik/laporan/{report_type}/ekspor/pdf/", params).status_code, 403)


class StockReportTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-laporan-stok", password="Pass-owner-123!")
        self.cashier = User.objects.create_user(username="kasir-laporan-stok", password="Pass-cashier-123!", role=User.Role.CASHIER)
        category = Category.objects.create(name="Laporan stok")
        self.active = Product.objects.create(sku="STOCK-REPORT-A", name="Produk Aktif", category=category,
            purchase_price=Decimal("9000.00"), average_cost=Decimal("12.34"), minimum_stock=5)
        self.archived = Product.objects.create(sku="STOCK-REPORT-B", name="Produk Arsip", category=category,
            purchase_price=Decimal("100.00"), average_cost=Decimal("50.25"), minimum_stock=1)
        self.today = timezone.localdate()
        apply_stock_movement(product_id=self.active.pk, movement_type=StockMovement.MovementType.OPENING,
            quantity=5, reason="Stok awal laporan", movement_date=self.today - timedelta(days=2), user=self.cashier)
        apply_stock_movement(product_id=self.active.pk, movement_type=StockMovement.MovementType.OUTBOUND,
            quantity=-1, reason="Barang rusak", movement_date=self.today, user=self.cashier)
        apply_stock_movement(product_id=self.archived.pk, movement_type=StockMovement.MovementType.OPENING,
            quantity=2, reason="Stok arsip", movement_date=self.today - timedelta(days=2), user=self.cashier)
        self.archived.refresh_from_db()
        self.archived.is_archived = True
        self.archived.save(update_fields=("is_archived",))

    def test_laporan_stok_hanya_untuk_pemilik(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get("/pemilik/laporan/stok/").status_code, 403)

    def test_persediaan_memakai_stok_dan_hpp_rata_rata_dan_menyertakan_produk_arsip(self):
        self.client.force_login(self.owner)
        response = self.client.get("/pemilik/laporan/stok/", {
            "period": "custom", "date_from": self.today.isoformat(), "date_to": self.today.isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["inventory_value"], Decimal("149.86"))
        rows = {row["product"].pk: row for row in response.context["products"]}
        self.assertEqual(rows[self.active.pk]["product"].stock, 4)
        self.assertTrue(rows[self.active.pk]["is_low"])
        self.assertEqual(rows[self.active.pk]["inventory_value"], Decimal("49.36"))
        self.assertEqual(rows[self.archived.pk]["product"].stock, 2)
        self.assertFalse(rows[self.archived.pk]["is_low"])
        self.assertEqual(rows[self.archived.pk]["inventory_value"], Decimal("100.50"))
        self.assertContains(response, "Produk Arsip")
        self.assertContains(response, "Arsip")
        self.assertContains(response, "Rp149,86")

    def test_histori_masuk_keluar_difilter_periode(self):
        self.client.force_login(self.owner)
        response = self.client.get("/pemilik/laporan/stok/", {
            "period": "custom", "date_from": self.today.isoformat(), "date_to": self.today.isoformat(),
        })
        movements = list(response.context["movements"])
        self.assertEqual(len(movements), 1)
        self.assertEqual(movements[0].product, self.active)
        self.assertEqual(movements[0].quantity, -1)
        self.assertContains(response, "Barang rusak")
        self.assertNotContains(response, "Stok awal laporan")


class HalamanBerandaTests(TestCase):
    def test_beranda_menampilkan_layout_dasar(self):
        user = User.objects.create_user(username="pemilik", password="KataSandi-kuat-123!")
        self.client.force_login(user)
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Dashboard Pemilik")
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
        self.assertRedirects(response, "/kasir/", fetch_redirect_response=False)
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


class StockInTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-stok-masuk", password="Pass-pemilik-123!")
        self.category = Category.objects.create(name="Kategori Penerimaan")
        self.product = Product.objects.create(
            sku="IN-001", name="Produk Penerimaan", category=self.category,
            purchase_price=Decimal("100.00"), selling_price=Decimal("200.00"),
        )
        self.client.force_login(self.owner)

    def payload(self, **overrides):
        values = {
            "product": str(self.product.pk),
            "quantity": "4",
            "unit_purchase_price": "120.25",
            "movement_date": "2026-12-10",
            "description": "Pembelian pemasok A",
            "idempotency_key": str(uuid.uuid4()),
        }
        values.update(overrides)
        return values

    def test_form_stok_masuk_menyimpan_movement_hpp_harga_dan_log(self):
        response = self.client.get("/stok/masuk/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Harga beli per unit")
        self.assertContains(response, "100.00")

        response = self.client.post("/stok/masuk/", self.payload())
        self.assertRedirects(response, "/stok/masuk/")
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 4)
        self.assertEqual(self.product.purchase_price, Decimal("120.25"))
        self.assertEqual(self.product.average_cost, Decimal("120.25"))

        movement = StockMovement.objects.get(product=self.product)
        self.assertEqual(movement.movement_type, StockMovement.MovementType.INBOUND)
        self.assertEqual(movement.quantity, 4)
        self.assertEqual(movement.stock_before, 0)
        self.assertEqual(movement.stock_after, 4)
        self.assertEqual(movement.movement_date.isoformat(), "2026-12-10")
        self.assertEqual(movement.reason, "Pembelian pemasok A")
        self.assertEqual(movement.user, self.owner)
        history = PriceHistory.objects.get(product=self.product, price_kind=PriceHistory.PriceKind.PURCHASE)
        self.assertEqual(history.old_price, Decimal("100.00"))
        self.assertEqual(history.new_price, Decimal("120.25"))
        self.assertEqual(ActivityLog.objects.get(activity="stok.masuk.dicatat").user, self.owner)

    def test_hpp_menggunakan_rata_rata_tertimbang_dan_harga_tetap_tidak_membuat_riwayat(self):
        self.client.post("/stok/masuk/", self.payload())
        self.client.post("/stok/masuk/", self.payload(
            quantity="2", unit_purchase_price="120.25", idempotency_key=str(uuid.uuid4()),
        ))
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 6)
        self.assertEqual(self.product.average_cost, Decimal("120.25"))
        self.assertEqual(PriceHistory.objects.filter(
            product=self.product, price_kind=PriceHistory.PriceKind.PURCHASE,
        ).count(), 1)

        response = self.client.post("/stok/masuk/", self.payload(
            quantity="3", unit_purchase_price="130.25", idempotency_key=str(uuid.uuid4()),
        ))
        self.assertEqual(response.status_code, 302)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 9)
        self.assertEqual(self.product.average_cost, Decimal("123.58"))
        history = PriceHistory.objects.filter(
            product=self.product, price_kind=PriceHistory.PriceKind.PURCHASE,
        ).order_by("-pk").first()
        self.assertEqual(history.old_price, Decimal("120.25"))
        self.assertEqual(history.new_price, Decimal("130.25"))

    def test_hpp_tie_dibulatkan_naik_ke_dua_desimal(self):
        first = self.payload(quantity="1", unit_purchase_price="1.00")
        self.client.post("/stok/masuk/", first)
        second = self.payload(quantity="1", unit_purchase_price="1.01", idempotency_key=str(uuid.uuid4()))
        self.client.post("/stok/masuk/", second)
        self.product.refresh_from_db()
        self.assertEqual(self.product.average_cost, Decimal("1.01"))

    def test_pengiriman_form_ulang_dengan_kunci_yang_sama_tidak_menambah_stok(self):
        payload = self.payload()
        self.client.post("/stok/masuk/", payload)
        response = self.client.post("/stok/masuk/", payload, follow=True)
        self.assertContains(response, "sudah diproses")
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 4)
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)
        self.assertEqual(ActivityLog.objects.filter(activity="stok.masuk.dicatat").count(), 1)

    def test_harga_beli_wajib_dan_jumlah_bilangan_bulat_positif(self):
        response = self.client.post("/stok/masuk/", self.payload(unit_purchase_price=""))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].has_error("unit_purchase_price"))
        response = self.client.post("/stok/masuk/", self.payload(quantity="0"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].has_error("quantity"))
        response = self.client.post("/stok/masuk/", self.payload(quantity="1.5"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].has_error("quantity"))
        self.assertEqual(self.product.stock, 0)
        self.assertFalse(StockMovement.objects.exists())

    def test_update_stok_hpp_harga_dan_riwayat_berlangsung_atomik(self):
        with patch("core.views.PriceHistory.objects.create", side_effect=RuntimeError("gagal mencatat harga")):
            with self.assertRaises(RuntimeError):
                self.client.post("/stok/masuk/", self.payload())
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 0)
        self.assertEqual(self.product.purchase_price, Decimal("100.00"))
        self.assertEqual(self.product.average_cost, Decimal("0.00"))
        self.assertFalse(StockMovement.objects.exists())
        self.assertFalse(PriceHistory.objects.exists())
        self.assertFalse(ActivityLog.objects.filter(activity="stok.masuk.dicatat").exists())

    def test_hanya_pemilik_atau_kasir_yang_diizinkan_dapat_mencatat_stok_masuk(self):
        response = self.client.get("/stok/masuk/")
        self.assertContains(response, "100.00")

        cashier = User.objects.create_user(
            username="kasir-tanpa-izin", password="Pass-kasir-123!", role=User.Role.CASHIER
        )
        self.client.force_login(cashier)
        self.assertEqual(self.client.get("/stok/masuk/").status_code, 403)
        self.assertEqual(self.client.post("/stok/masuk/", self.payload()).status_code, 403)

        cashier.can_receive_stock = True
        cashier.save(update_fields=("can_receive_stock",))
        self.client.force_login(cashier)
        self.assertEqual(self.client.get("/stok/masuk/").status_code, 200)
        response = self.client.post("/stok/masuk/", self.payload())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(StockMovement.objects.get().user, cashier)


class StockOutAndAdjustmentTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-keluar", password="Pass-pemilik-123!")
        self.category = Category.objects.create(name="Kategori Keluar")
        self.product = Product.objects.create(
            sku="OUT-001", name="Produk Keluar", category=self.category,
            average_cost=Decimal("42.55"),
        )
        apply_stock_movement(
            product_id=self.product.pk,
            movement_type=StockMovement.MovementType.OPENING,
            quantity=10,
            reason="Stok awal uji",
            user=self.owner,
        )
        self.client.force_login(self.owner)

    def post_values(self, **overrides):
        values = {
            "product": self.product.pk,
            "quantity": "3",
            "reason": "Barang rusak",
            "actual_stock": "7",
            "idempotency_key": str(uuid.uuid4()),
        }
        values.update(overrides)
        return values

    def test_stok_keluar_wajib_alasan_mengurangi_stok_dan_menjaga_hpp(self):
        payload = self.post_values()
        response = self.client.post("/stok/keluar/", payload)
        self.assertRedirects(response, "/stok/keluar/")
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 7)
        self.assertEqual(self.product.average_cost, Decimal("42.55"))
        movement = StockMovement.objects.get(movement_type=StockMovement.MovementType.OUTBOUND)
        self.assertEqual(movement.quantity, -3)
        self.assertEqual(movement.stock_before, 10)
        self.assertEqual(movement.stock_after, 7)
        self.assertEqual(movement.reason, "Barang rusak")
        self.assertEqual(movement.user, self.owner)
        self.assertTrue(ActivityLog.objects.filter(activity="stok.keluar.dicatat", user=self.owner).exists())

        response = self.client.post("/stok/keluar/", self.post_values(reason=""))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].has_error("reason"))
        self.assertEqual(self.product.stock, 7)

    def test_stok_keluar_menolak_stok_negatif_dan_pengiriman_ulang(self):
        response = self.client.post("/stok/keluar/", self.post_values(quantity="11"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Stok tidak mencukupi")
        self.assertEqual(StockMovement.objects.filter(movement_type=StockMovement.MovementType.OUTBOUND).count(), 0)

        payload = self.post_values(quantity="3")
        self.client.post("/stok/keluar/", payload)
        response = self.client.post("/stok/keluar/", payload, follow=True)
        self.assertContains(response, "sudah diproses")
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 7)
        self.assertEqual(StockMovement.objects.filter(movement_type=StockMovement.MovementType.OUTBOUND).count(), 1)
        self.assertEqual(ActivityLog.objects.filter(activity="stok.keluar.dicatat").count(), 1)

    def test_penyesuaian_menghitung_selisih_mencatat_dan_hpp_tetap(self):
        response = self.client.post("/stok/penyesuaian/", self.post_values(actual_stock="7"))
        self.assertRedirects(response, "/stok/penyesuaian/")
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 7)
        self.assertEqual(self.product.average_cost, Decimal("42.55"))
        movement = StockMovement.objects.get(movement_type=StockMovement.MovementType.ADJUSTMENT)
        self.assertEqual(movement.quantity, -3)
        self.assertEqual(movement.stock_before, 10)
        self.assertEqual(movement.stock_after, 7)
        self.assertEqual(movement.reason, "Barang rusak")
        adjustment_log = ActivityLog.objects.get(activity="stok.disesuaikan")
        self.assertEqual(adjustment_log.changes["stok_sistem"], 10)
        self.assertEqual(adjustment_log.changes["stok_aktual"], 7)
        self.assertEqual(adjustment_log.changes["selisih"], -3)

    def test_penyesuaian_mendukung_penambahan_selisih_dan_menolak_stok_sama(self):
        self.client.post("/stok/penyesuaian/", self.post_values(actual_stock="13"))
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 13)
        addition = StockMovement.objects.get(movement_type=StockMovement.MovementType.ADJUSTMENT)
        self.assertEqual(addition.quantity, 3)
        self.assertEqual(addition.stock_before, 10)
        self.assertEqual(addition.stock_after, 13)

        movement_count = StockMovement.objects.count()
        response = self.client.post("/stok/penyesuaian/", self.post_values(actual_stock="13"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "tidak ada perubahan")
        self.assertEqual(StockMovement.objects.count(), movement_count)
        self.assertEqual(ActivityLog.objects.filter(activity="stok.disesuaikan").count(), 1)

    def test_kirim_ulang_penyesuaian_tidak_mengubah_stok_dua_kali(self):
        payload = self.post_values(actual_stock="6")
        self.client.post("/stok/penyesuaian/", payload)
        response = self.client.post("/stok/penyesuaian/", payload, follow=True)
        self.assertContains(response, "sudah diproses")
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 6)
        self.assertEqual(StockMovement.objects.filter(movement_type=StockMovement.MovementType.ADJUSTMENT).count(), 1)
        self.assertEqual(ActivityLog.objects.filter(activity="stok.disesuaikan").count(), 1)

    def test_penyesuaian_stok_dan_log_disimpan_atomik(self):
        with patch("core.views.log_activity", side_effect=RuntimeError("gagal mencatat audit")):
            with self.assertRaises(RuntimeError):
                self.client.post("/stok/keluar/", self.post_values())
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 10)
        self.assertFalse(StockMovement.objects.filter(movement_type=StockMovement.MovementType.OUTBOUND).exists())

    def test_kasir_ditolak_meskipun_diizinkan_mencatat_stok_masuk(self):
        cashier = User.objects.create_user(
            username="kasir-terbatas", password="Pass-kasir-123!", role=User.Role.CASHIER,
            can_receive_stock=True,
        )
        self.client.force_login(cashier)
        for url, payload in (
            ("/stok/keluar/", self.post_values()),
            ("/stok/penyesuaian/", self.post_values(actual_stock="7")),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, payload).status_code, 403)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 10)


class LowStockFeatureTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="pemilik-stok-min", password="Pass-pemilik-123!")
        self.category = Category.objects.create(name="Kategori Stok Minimum")
        self.client.force_login(self.owner)

    def create_product(self, sku, *, stock, minimum_stock, archived=False):
        product = Product.objects.create(
            sku=sku, name=f"Produk {sku}", category=self.category, minimum_stock=minimum_stock,
        )
        if stock:
            apply_stock_movement(
                product_id=product.pk,
                movement_type=StockMovement.MovementType.OPENING,
                quantity=stock,
                reason="Persiapan tes",
                user=self.owner,
            )
        if archived:
            product.is_archived = True
            product.save(update_fields=("is_archived",))
        return product

    def test_daftar_hanya_memuat_produk_aktif_di_bawah_atau_tepat_batas(self):
        equal = self.create_product("MIN-EQ", stock=2, minimum_stock=2)
        below = self.create_product("MIN-BELOW", stock=1, minimum_stock=3)
        self.create_product("MIN-ABOVE", stock=4, minimum_stock=3)
        self.create_product("MIN-ARCHIVE", stock=0, minimum_stock=3, archived=True)

        response = self.client.get("/pemilik/stok-menipis/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.context["products"].values_list("pk", flat=True)), {equal.pk, below.pk})
        self.assertContains(response, "Produk MIN-EQ")
        self.assertContains(response, "Produk MIN-BELOW")
        self.assertContains(response, "Stok saat ini")
        self.assertContains(response, "Stok minimum")
        self.assertContains(response, "Aktif")
        self.assertNotContains(response, "MIN-ABOVE")
        self.assertNotContains(response, "MIN-ARCHIVE")

    def test_daftar_produk_menandai_stok_menipis_aktif_saja(self):
        self.create_product("MARK-LOW", stock=1, minimum_stock=2)
        self.create_product("MARK-HIGH", stock=3, minimum_stock=2)
        self.create_product("MARK-ARCH", stock=0, minimum_stock=2, archived=True)

        response = self.client.get("/pemilik/produk/")
        self.assertContains(response, "Stok menipis")
        self.assertContains(response, "Produk MARK-LOW")
        self.assertEqual(response.content.count(b'class="badge text-bg-warning">Stok menipis</span>'), 1)

    def test_daftar_stok_menipis_hanya_dapat_dilihat_pemilik(self):
        cashier = User.objects.create_user(
            username="kasir-stok-min", password="Pass-kasir-123!", role=User.Role.CASHIER,
        )
        self.client.force_login(cashier)
        self.assertEqual(self.client.get("/pemilik/stok-menipis/").status_code, 403)

    def test_peringatan_muncul_setelah_stok_masuk_mencapai_batas(self):
        product = self.create_product("WARN-IN", stock=0, minimum_stock=3)
        response = self.client.post("/stok/masuk/", {
            "product": product.pk, "quantity": "3", "unit_purchase_price": "15.00",
            "movement_date": "2026-12-14", "description": "Penerimaan",
            "idempotency_key": str(uuid.uuid4()),
        }, follow=True)
        self.assertContains(response, "Peringatan stok menipis")
        self.assertContains(response, "batas minimum 3")

    def test_peringatan_muncul_setelah_stok_keluar_mencapai_batas(self):
        product = self.create_product("WARN-OUT", stock=4, minimum_stock=3)
        response = self.client.post("/stok/keluar/", {
            "product": product.pk, "quantity": "1", "reason": "Barang rusak",
            "idempotency_key": str(uuid.uuid4()),
        }, follow=True)
        self.assertContains(response, "Peringatan stok menipis")
        self.assertContains(response, "tersisa 3")

    def test_peringatan_muncul_setelah_penyesuaian_mencapai_batas(self):
        product = self.create_product("WARN-ADJ", stock=5, minimum_stock=3)
        response = self.client.post("/stok/penyesuaian/", {
            "product": product.pk, "actual_stock": "3", "reason": "Hitung fisik",
            "idempotency_key": str(uuid.uuid4()),
        }, follow=True)
        self.assertContains(response, "Peringatan stok menipis")
        self.assertContains(response, "tersisa 3")

    def test_tidak_ada_peringatan_jika_stok_setelah_perubahan_di_atas_batas(self):
        product = self.create_product("WARN-OK", stock=3, minimum_stock=3)
        response = self.client.post("/stok/masuk/", {
            "product": product.pk, "quantity": "1", "unit_purchase_price": "15.00",
            "movement_date": "2026-12-14", "description": "Penerimaan",
            "idempotency_key": str(uuid.uuid4()),
        }, follow=True)
        self.assertNotContains(response, "Peringatan stok menipis")


@override_settings(ROOT_URLCONF="core.tests_urls")
class RoleAccessTests(TestCase):
    @override_settings(ROOT_URLCONF="config.urls")
    def test_semua_url_terdaftar_memiliki_kebijakan_akses_dan_kasir_ditolak_di_url_pemilik(self):
        from config.urls import urlpatterns
        from django.urls import URLPattern
        public_routes = {"masuk/", "keluar/"}
        policy_routes = []
        anon = Client()
        for pattern in urlpatterns:
            if not isinstance(pattern, URLPattern):
                if pattern.pattern._route == "admin/":
                    self.assertIsNotNone(pattern.urlconf_name)  # Django Admin's built-in staff gate.
                    self.assertEqual(anon.get("/admin/").status_code, 302)
                    continue
                self.fail(f"URL baru belum diaudit: {pattern}")
            route = pattern.pattern._route
            view = pattern.callback
            if route not in public_routes and not hasattr(view, "_pos_access_policy"):
                self.fail(f"URL {route} belum memiliki aturan akses eksplisit")
            if route in public_routes:
                continue
            variants = [("sales", "pdf")]
            if "ekspor" in route:
                variants = [(report, fmt) for report in ("sales", "profit", "best_sellers", "stock", "cash")
                            for fmt in ("pdf", "xlsx")]
            for report, file_format in variants:
                concrete = route
                replacements = {"int": "1", "slug": report, "str": file_format, "uuid": str(uuid.uuid4())}
                for converter, replacement in replacements.items():
                    concrete = re.sub(rf"<{converter}:[^>]+>", replacement, concrete)
                policy_routes.append((route, "/" + concrete, view._pos_access_policy))

        cashier = User.objects.create_user(username="kasir-audit-url", password="Pass-cashier-123!", role=User.Role.CASHIER)
        self.client.force_login(cashier)
        for route, path, policy in policy_routes:
            with self.subTest(route=route, method="GET"):
                anonymous_response = anon.get(path)
                self.assertEqual(anonymous_response.status_code, 302)
                self.assertIn("/masuk/", anonymous_response["Location"])
                response = self.client.get(path)
                if policy == frozenset({User.Role.OWNER}):
                    self.assertEqual(response.status_code, 403)
                elif policy == "stock_in":
                    self.assertEqual(response.status_code, 403)
            with self.subTest(route=route, method="POST"):
                anonymous_response = anon.post(path, {})
                self.assertEqual(anonymous_response.status_code, 302)
                self.assertIn("/masuk/", anonymous_response["Location"])
                response = self.client.post(path, {})
                if policy == frozenset({User.Role.OWNER}):
                    self.assertEqual(response.status_code, 403)
                elif policy == "stock_in":
                    self.assertEqual(response.status_code, 403)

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
        self.assertEqual(self.client.get("/kasir-dan-pemilik/").status_code, 200)

    def test_stok_masuk_menghormati_izin_kasir(self):
        cashier = User.objects.create_user(
            username="kasir", password="KataSandi-kasir-123!", role=User.Role.CASHIER,
            can_receive_stock=True,
        )
        self.client.force_login(cashier)
        self.assertEqual(self.client.get("/stok-masuk/").status_code, 200)


class MariaDBSaleConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def test_dua_koneksi_menjual_stok_terakhir_hanya_satu_berhasil(self):
        if connection.vendor != "mysql":
            self.skipTest("Tes konkurensi ini membutuhkan MariaDB/MySQL.")
        import threading
        from concurrent.futures import ThreadPoolExecutor

        owner = User.objects.create_user(username="owner-concurrency", password="Pass-owner-123!")
        session = open_cash_session(opening_balance=Decimal("0"), user=owner)
        category = Category.objects.create(name="Konkurensi")
        product = Product.objects.create(sku="LAST-ONE", name="Stok terakhir", category=category,
                                         selling_price=Decimal("1000.00"))
        apply_stock_movement(product_id=product.pk, movement_type=StockMovement.MovementType.OPENING,
                             quantity=1, reason="Stok terakhir untuk uji konkurensi", user=owner)
        # Keep this case focused on the row lock in create_sale.
        barrier = threading.Barrier(2)
        def sell(key):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return create_sale(cart={str(product.pk): 1}, cash_session_id=session.pk, cashier=owner,
                                   cash_amount=Decimal("1000"), qris_amount=Decimal("0"),
                                   idempotency_key=uuid.uuid4())
            except Exception as exc:
                return exc
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(sell, range(2)))
        successes = [result for result in results if isinstance(result, tuple)]
        failures = [result for result in results if isinstance(result, InsufficientStockError)]
        self.assertEqual(len(successes), 1, results)
        self.assertEqual(len(failures), 1, results)
        product.refresh_from_db()
        self.assertEqual(product.stock, 0)
        self.assertEqual(Sale.objects.count(), 1)
