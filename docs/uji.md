# Bukti pengujian penerimaan (tugas 6.1)

SRS: `docs/srs.md` v1.7, AC-01 sampai AC-20; keputusan tambahan: `docs/keputusan.md`.

Suite penuh telah dijalankan pada MariaDB dari venv bersih: **126/126 lulus**. Status otomatis pada tabel merujuk ke hasil itu. Uji browser/printer AC-06 masih menunggu bukti manual. Untuk menjalankan suite: `python manage.py test`.

## Pemetaan AC dan bukti

| AC | Bukti otomatis | Status | Langkah uji manual |
|---|---|---|---|
| AC-01 | `ProductManagementTests`: tambah/ubah, validasi, arsip dan aktifkan produk; `CategoryManagementTests` menguji kategori pendukung. | Lulus otomatis (126/126). | Login Pemilik, buka Produk, tambah produk, ubah harga, arsipkan; pastikan produk tetap tercatat dan bisa diaktifkan. |
| AC-02 | `PointOfSaleCartTests.test_cari_nama_sku_dan_barcode_menampilkan_info_server`, `test_enter_scan_barcode_menambahkan_satu_barang_dengan_harga_server`. | Lulus otomatis (126/126). | Login Kasir, buka Kasir, scan barcode terdaftar dan pastikan produk serta harga server tampil. |
| AC-03 | `PointOfSaleCartTests.test_tambah_ubah_hapus_dan_stok_divalidasi_di_backend`. | Lulus otomatis (126/126). | Tambahkan barang ke keranjang, ubah kuantitas, lalu hapus barang. |
| AC-04 | `DiscountCalculationTests` menguji subtotal, diskon produk/transaksi/khusus, urutan K-03, pembulatan K-04, K-05, K-11; `SpecialDiscountPinTests` menguji diskon khusus. | Lulus otomatis (126/126). | Terapkan diskon produk dan transaksi dari akun Pemilik, lalu buat transaksi; bandingkan jumlah diskon dan total. |
| AC-05 | `PointOfSaleCartTests.test_pembayaran_gabungan_snapshot_stok_kembalian_dan_idempotensi`, `test_kolom_tunai_kosong_dan_qris_3500_dapat_dibayar`, `test_pembayaran_kurang_ditolak_tanpa_mengurangi_stok`. | Lulus otomatis (126/126). | Buat transaksi tunai dan gabungan tunai/QRIS, konfirmasi QRIS, periksa kembalian. |
| AC-06 | `PointOfSaleCartTests.test_struk_menggunakan_snapshot_harga_diskon_pembayaran_dan_lebar_cetak`, `test_identitas_toko_dapat_diubah_pemilik_dan_muncul_pada_struk`. Memastikan alamat, lebar, dan ukuran halaman berdasarkan tinggi elemen tercantum di halaman. | Lulus otomatis untuk render; hasil cetak fisik belum diuji. | Ikuti prosedur cetak di bawah. |
| AC-07 | `PointOfSaleCartTests.test_pembayaran_gabungan_snapshot_stok_kembalian_dan_idempotensi`; layanan penjualan menguji perubahan stok. | Lulus otomatis (126/126). | Catat stok, selesaikan penjualan, pastikan stok turun sesuai kuantitas. |
| AC-08 | `SaleHistoryAndVoidTests` dan `SaleVoidAtomicTests`: alasan, PIN, sesi, refund, stok kembali, histori, rollback. | Lulus otomatis (126/126). | Void transaksi pada sesi terbuka dengan PIN Pemilik benar, lalu cek stok, status, alasan, dan metode refund. |
| AC-09 | `StockMovementServiceTests`, `StockInTests`, `StockOutAndAdjustmentTests`, `StockReportTests`. | Lulus otomatis (126/126). | Jalankan stok masuk, keluar, penyesuaian, lalu periksa histori stok. |
| AC-10 | `DashboardTests.test_dashboard_menggunakan_metrik_laporan_snapshot_dan_mengecualikan_void`. | Lulus otomatis (126/126). | Login Pemilik dan periksa ringkasan dashboard terhadap transaksi periode terpilih. |
| AC-11 | `SalesReportTests.test_filter_harian_mingguan_bulanan_dan_rentang_tanggal`, tes batas hari Jakarta. | Lulus otomatis (126/126). | Buka laporan penjualan dan coba filter harian, mingguan, bulanan, serta tanggal khusus. |
| AC-12 | `ProfitReportTests.test_laporan_keuntungan_dan_produk_terlaris_memakai_snapshot_diskon_expense_dan_void`; tes alokasi K-15 pada `DiscountCalculationTests`. | Lulus otomatis (126/126). | Bandingkan laporan laba dengan penjualan, HPP snapshot, diskon, dan pengeluaran. |
| AC-13 | `CashLedgerTests.test_pemilik_dapat_mencatat_dan_melihat_pemasukan_pengeluaran_dengan_audit`, tes non-tunai/sesi dan laporan kas. | Lulus otomatis (126/126). | Catat pemasukan dan pengeluaran tunai/non-tunai; periksa laporan kas dan saldo sesi. |
| AC-14 | `ReportExportTests.test_semua_laporan_dapat_diunduh_pdf_dan_xlsx_dengan_identitas_dan_filter`, `test_excel_menyimpan_angka_sebagai_numerik_dan_teks_awalan_rumus_sebagai_teks`, `test_ekspor_mengikuti_filter_dan_hanya_pemilik`; tes URL menyeluruh untuk semua lima laporan dan dua format sebagai Kasir. | Lulus otomatis (126/126). | Sebagai Pemilik, ekspor laporan penjualan, laba, terlaris, stok, dan kas ke PDF serta XLSX; login Kasir dan pastikan jalur ekspor ditolak. |
| AC-15 | `RoleAccessTests.test_semua_url_terdaftar_memiliki_kebijakan_akses_dan_kasir_ditolak_di_url_pemilik` memeriksa seluruh pola URL aplikasi, GET dan POST, memastikan view punya kebijakan eksplisit, anon diarahkan ke login, serta Kasir menerima 403 pada URL khusus Pemilik termasuk varian ekspor. Django Admin memakai gerbang staf bawaan dan diuji terpisah. | Lulus otomatis (126/126). | Login sebagai Kasir dan coba menu Pemilik; pastikan halaman tidak bisa dibuka. |
| AC-16 | `MariaDBSaleConcurrencyTests.test_dua_koneksi_menjual_stok_terakhir_hanya_satu_berhasil` memakai dua thread dan koneksi MariaDB, menjual stok terakhir serentak, memeriksa satu hasil sukses dan stok nol; tes rollback/idempotensi transaksi juga ada. | Lulus otomatis pada MariaDB; tes dijalankan dan tidak dilewati. | Jalankan suite pada MariaDB. Tidak ada simulasi manual yang menggantikan tes dua koneksi ini. |
| AC-17 | `StockMovementServiceTests.test_layanan_menolak_stok_negatif_tanpa_mengubah_data`, `PointOfSaleCartTests.test_pembayaran_kurang_ditolak_tanpa_mengurangi_stok`. | Lulus otomatis (126/126). | Coba menjual kuantitas lebih dari stok tersedia; transaksi harus ditolak dan stok tetap. |
| AC-18 | `CashSessionTests.test_buka_tutup_menghitung_selisih_mencatat_audit_dan_sesi_terkunci`, `CashLedgerTests`. | Lulus otomatis (126/126). | Buka sesi dengan modal, tutup dengan uang fisik berbeda, lalu lihat selisih. |
| AC-19 | `SpecialDiscountPinTests` dan `SaleVoidAtomicTests`: PIN salah/benar, pembatasan percobaan, void dan otorisasi. | Lulus otomatis (126/126). | Coba diskon khusus dan void dengan PIN salah lalu benar; transaksi tanpa diskon khusus tetap dapat berjalan. |
| AC-20 | `DiscountSettingsTests.test_kasir_tidak_dapat_mengatur_diskon`, `SpecialDiscountPinTests.test_diskon_khusus_di_hal_kasir_diterapkan_setelah_diskon_otomatis_dan_audit_tanpa_pin`, dan tes kalkulasi diskon. | Lulus otomatis (126/126). | Setel diskon sebagai Pemilik, login Kasir, buat transaksi dan pastikan diskon otomatis diterapkan serta pengaturan ditolak. |

## Uji browser dan cetak struk (AC-06)

1. Jalankan server dengan `python manage.py runserver`, login, dan buat satu transaksi dengan beberapa item serta nama produk panjang.
2. Pada halaman struk, pastikan nama/alamat toko, waktu, item, total, pembayaran, dan kembalian terlihat. Ubah lebar 58 mm dan 80 mm, pastikan tidak ada kolom terpotong.
3. Tekan **Cetak struk**. Pada dialog print, pilih printer thermal atau **Save to PDF**, skala 100%, margin tanpa margin. Pastikan struk hanya sepanjang isinya dan tidak ada halaman kosong tambahan.
4. Ulangi dengan keranjang kecil dan besar. Tinggi halaman yang dicetak harus bertambah mengikuti isi; pastikan item terakhir dan total tetap tercetak.
5. Catat browser, versi, printer/driver, ukuran 58/80 mm, hasil kedua variasi, dan tanggal pengujian di bawah. Jangan tandai uji manual berhasil sebelum diverifikasi.

| Tanggal | Browser/versi | Printer/driver | 58 mm (pendek/panjang) | 80 mm (pendek/panjang) | Penguji |
|---|---|---|---|---|---|
| Belum diuji manual | — | — | Belum ada bukti | Belum ada bukti | — |

## Catatan instalasi

`requirements.txt` dipin dari `pip freeze` lingkungan `.venv` proyek dan dicocokkan kembali dengan hasil `pip freeze` venv bersih. Instalasi di `/tmp/pos-umkm-fresh` berhasil, lalu seluruh 126 tes juga lulus dari venv itu. Pembangunan `mysqlclient` dari source pada Linux memerlukan paket sistem `libmariadb-dev` dan `pkg-config` (serta toolchain compiler C bila belum tersedia); pemasangan venv ini mendapat wheel binary.
