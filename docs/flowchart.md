# Alur proses (ringkasan teks dari flowchart)

## 1. Utama ![](gambar/flowchart-1.png)
Login (gagal: pesan, ulangi) → tentukan role → jika memulai sesi harian: catat modal awal → menu sesuai hak akses
(produk, stok, kasir, laporan, riwayat/audit, pengaturan) → jika selesai dan memilih tutup sesi: hitung uang fisik,
catat kas akhir, tampilkan selisih → logout.

## 2. Kasir ![](gambar/flowchart-2.png)
1. Cari (nama/SKU/barcode) atau scan. Tidak ditemukan atau tidak aktif: notifikasi, cari lagi.
2. Isi kuantitas bulat positif. Stok kurang: pesan, isi ulang.
3. Masuk keranjang (bisa ubah/hapus); hitung subtotal dan diskon otomatis; ulangi untuk produk lain.
4. Diskon khusus (opsional): PIN Pemilik dan nominal; PIN salah kembali ke diskon otomatis.
5. Pilih Tunai/QRIS/kombinasi, isi nominal. Kurang: minta input lagi.
6. Simpan atomik: transaksi, detail, pembayaran, snapshot harga/HPP, kurangi stok, stock movement.
7. Cetak struk 58/80 mm, tampilkan nomor dan kembalian.

## 3. Produk dan kategori (Pemilik) ![](gambar/flowchart-3.png)
- Produk: tambah/lihat/edit/arsip/aktifkan → validasi (SKU unik, barcode unik jika diisi, harga tidak negatif)
  → simpan dan catat histori harga → opsional buat barcode internal dan cetak label.
- Kategori: tambah/lihat/edit/arsip → validasi → simpan.

## 4. Stok ![](gambar/flowchart-4.png)
- Masuk (Pemilik / Kasir berizin): produk, jumlah, tanggal, keterangan.
- Keluar (Pemilik): jumlah dan alasan wajib. Penyesuaian (Pemilik): stok aktual dan alasan.
- Validasi: bilangan bulat; masuk/keluar > 0; keluar ≤ stok; stok aktual ≥ 0.
- Stok masuk: HPP = (nilai lama + nilai masuk) ÷ (jumlah lama + jumlah masuk).
- Simpan movement (waktu, produk, jenis, jumlah, sebelum/sesudah, referensi, pengguna), perbarui stok,
  peringatkan jika stok ≤ minimum.

## 5. Laporan dan keuangan ![](gambar/flowchart-5.png)
- Laporan (penjualan, keuntungan, stok, produk terlaris) dengan filter periode; void tidak dihitung; ekspor PDF/.xlsx sesuai filter.
- Dashboard: omzet, transaksi, produk terjual, estimasi laba kotor, pengeluaran, terlaris, stok menipis.
- Catat pemasukan/pengeluaran. Buka/tutup kasir (Pemilik/Kasir).

## 6. Riwayat dan audit ![](gambar/flowchart-6.png)
- Cari transaksi (nomor, tanggal, kasir) → detail → opsional cetak ulang → opsional void:
  alasan + PIN Pemilik (gagal: tolak) → status void, kembalikan stok, keluarkan dari penjualan bersih.
- Audit aktivitas khusus Pemilik: pengguna, waktu, aktivitas, objek/perubahan.
