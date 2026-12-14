# Daftar tugas

## Fase 1: Fondasi
- [x] 1.1 Proyek Django, koneksi MariaDB lewat .env, layout Bootstrap
- [x] 1.2 Model Pengguna (role, PIN hash, izin stok masuk), login/logout (NFR-01)
- [x] 1.3 Pembatasan akses per role (AC-15)
- [x] 1.4 Log aktivitas

## Fase 2: Produk
- [x] 2.1 Kategori (FR-PR-03)
- [x] 2.2 CRUD dan arsip produk (FR-PR-01, 02, 04, 08; AC-01)
- [x] 2.3 Riwayat harga (FR-PR-09; K-09)
- [x] 2.4 Barcode pabrikan dan internal (FR-PR-05, 06)

## Fase 3: Stok (terapkan K-01, K-02, K-04)
- [x] 3.1 Layanan pergerakan stok (FR-ST-06, 07)
- [x] 3.2 Stok masuk dan HPP rata-rata (FR-ST-01, 08; K-01)
- [x] 3.3 Stok keluar dan penyesuaian (FR-ST-02 s.d. 04)
- [x] 3.4 Peringatan stok minimum (FR-ST-05)

## Fase 4: Kasir (terapkan K-02 s.d. K-08)
- [x] 4.1 Buka/tutup kasir (FR-KU-05; AC-18; K-07)
- [x] 4.2 Pencarian, scanner, keranjang (FR-KS-01 s.d. 07; AC-02, 03; K-07)
- [x] 4.3 Diskon dan PIN (FR-KS-09, 10; AC-04, 19, 20; K-03, K-04, K-05, K-10, K-11)
- [x] 4.4 Pembayaran dan simpan atomik (FR-KS-08, 11 s.d. 16; AC-05, 07, 16, 17; K-07, K-08)
- [x] 4.5 Struk 58/80 mm (FR-KS-17 s.d. 20; AC-06)
- [x] 4.6 Riwayat dan void (FR-KS-21 s.d. 25; AC-08; K-02, K-06)

## Fase 5: Laporan
- [x] 5.1 Pemasukan, pengeluaran, laporan kas (FR-KU-01 s.d. 04; AC-13; K-12 s.d. K-14)
- [x] 5.2 Laporan penjualan (FR-LP-02 s.d. 04; AC-11)
- [x] 5.3 Laba dan produk terlaris (FR-LP-05, 07; AC-12; K-15)
- [x] 5.4 Laporan stok dan nilai persediaan (FR-LP-08, 09; AC-09)
- [x] 5.5 Dashboard (FR-LP-01; AC-10)
- [x] 5.6 Ekspor PDF dan Excel (FR-EK-01, 02; AC-14)

## Fase 6: Pengujian dan deploy
- [ ] 6.1 Uji seluruh AC-01 s.d. AC-20
- [ ] 6.2 Uji scanner dan printer thermal
- [ ] 6.3 Backup dan restore (NFR-05)
- [ ] 6.4 Deploy Nginx, Gunicorn, HTTPS
